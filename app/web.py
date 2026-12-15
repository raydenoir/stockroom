import re
import secrets
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode
from uuid import UUID, uuid4

import jwt
from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import authenticate, create_token, user_from_token
from app.catalog import list_products, list_stores
from app.database import get_db
from app.errors import ServiceError
from app.models import Store, User
from app.order_queries import list_orders, read_order
from app.order_service import reserve
from app.order_transitions import transition
from app.quotes import quotes_for_request
from app.schemas import OrderCreate

router = APIRouter(include_in_schema=False)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
SESSION_COOKIE = "stockroom_session"
CSRF_COOKIE = "stockroom_csrf"


def money(value):
    whole = f"{value // 100:,}".replace(",", " ")
    return f"{whole},{value % 100:02d} ₽"


templates.env.filters["money"] = money
templates.env.filters["timestamp"] = lambda value: value.strftime(
    "%d.%m.%Y %H:%M:%S UTC"
)
templates.env.globals["statuses"] = {
    "reserved": "Зарезервирован",
    "confirmed": "Выдан",
    "cancelled": "Отменён",
    "expired": "Срок истёк",
}


def session_binding(request: Request):
    return sha256(request.cookies.get(SESSION_COOKIE, "").encode()).hexdigest()


def page(request: Request, template: str, context=None, status_code=200):
    settings = request.app.state.settings
    cookie = request.cookies.get(CSRF_COOKIE) or secrets.token_urlsafe(32)
    token = jwt.encode(
        {
            "csrf": cookie,
            "session": session_binding(request),
            "iss": "stockroom-form",
            "exp": datetime.now(UTC) + timedelta(hours=settings.token_hours),
        },
        settings.jwt_secret.get_secret_value(),
        algorithm="HS256",
    )
    response = templates.TemplateResponse(
        request=request,
        name=template,
        context={
            "csrf": token,
            "user": getattr(request.state, "user", None),
            "store_name": getattr(request.state, "store_name", None),
            **(context or {}),
        },
        status_code=status_code,
    )
    response.set_cookie(
        CSRF_COOKIE,
        cookie,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        max_age=settings.token_hours * 3600,
    )
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self'; frame-ancestors 'none'; "
        "form-action 'self'; base-uri 'none'"
    )
    response.headers["Cache-Control"] = "no-store"
    return response


def verify_form(request: Request, token: str):
    try:
        payload = jwt.decode(
            token,
            request.app.state.settings.jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            issuer="stockroom-form",
            options={"require": ["csrf", "session", "iss", "exp"]},
        )
        # связываем форму и с браузером, и с текущим входом в аккаунт
        cookie = request.cookies.get(CSRF_COOKIE, "")
        valid = cookie and secrets.compare_digest(
            payload["csrf"].encode(), cookie.encode()
        )
        valid = valid and secrets.compare_digest(
            payload["session"], session_binding(request)
        )
        if not valid:
            raise ValueError("form binding changed")
    except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError):
        raise ServiceError(
            403, "invalid_form", "Обновите страницу и повторите действие"
        ) from None


async def web_user(request: Request) -> User:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        try:
            user = await user_from_token(
                request.app.state.database, request.app.state.settings, token
            )
            request.state.user = user
            if user.store_id:
                async with request.app.state.database.sessions() as db:
                    store = await db.get(Store, user.store_id)
                    request.state.store_name = store.name if store else ""
            return user
        except ServiceError:
            pass
    raise HTTPException(303, headers={"Location": "/login"})


@router.get("/login")
async def login_page(request: Request):
    return page(request, "login.html")


@router.post("/login")
async def login(
    request: Request,
    username: str = Form(max_length=60),
    password: str = Form(max_length=1024),
    csrf: str = Form(default=""),
):
    verify_form(request, csrf)
    try:
        user = await authenticate(request.app.state.database, username, password)
    except ServiceError as error:
        return page(
            request,
            "login.html",
            {"error": error.message, "username": username},
            error.status_code,
        )
    settings = request.app.state.settings
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        SESSION_COOKIE,
        create_token(user.id, settings),
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        max_age=settings.token_hours * 3600,
    )
    return response


@router.post("/logout")
async def logout(
    request: Request, csrf: str = Form(default=""), user: User = Depends(web_user)
):
    verify_form(request, csrf)
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(SESSION_COOKIE)
    return response


@router.get("/")
async def catalog_page(
    request: Request,
    store_id: UUID | None = None,
    user: User = Depends(web_user),
    db: AsyncSession = Depends(get_db),
):
    if user.role == "staff":
        return RedirectResponse("/staff", 303)
    return await render_catalog(request, db, store_id)


async def render_catalog(
    request, db, store_id=None, error=None, form=None, status_code=200
):
    stores = await list_stores(db)
    selected = store_id or (stores[0].id if stores else None)
    products = await list_products(db, selected) if selected else []
    return page(
        request,
        "catalog.html",
        {
            "stores": stores,
            "selected": selected,
            "products": products,
            "keys": {product.id: str(uuid4()) for product in products},
            "error": error,
            "form": form or {},
        },
        status_code,
    )


@router.post("/reserve")
async def reserve_form(
    request: Request,
    store_id: str = Form(default=""),
    product_id: str = Form(default=""),
    quantity: str = Form(default=""),
    idempotency_key: str = Form(default=""),
    csrf: str = Form(default=""),
    user: User = Depends(web_user),
    db: AsyncSession = Depends(get_db),
):
    verify_form(request, csrf)
    if user.role != "customer":
        raise ServiceError(403, "customer_required", "Заказы оформляет покупатель")
    try:
        if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", idempotency_key):
            raise ValueError("invalid key")
        data = OrderCreate(
            store_id=store_id,
            items=[{"product_id": product_id, "quantity": int(quantity)}],
        )
        order, _ = await reserve(
            db,
            user,
            data,
            request.app.state.settings.reservation_seconds,
            idempotency_key,
        )
    except (ValueError, ValidationError, ServiceError) as error:
        if isinstance(error, ServiceError) and error.status_code not in {404, 409}:
            raise
        try:
            selected = UUID(store_id)
        except ValueError:
            selected = None
        status = error.status_code if isinstance(error, ServiceError) else 422
        message = (
            error.message
            if isinstance(error, ServiceError)
            else "Укажите целое количество от 1 до 1000 и выберите товар"
        )
        # сохраняем только поля каталога, пароль и произвольный адрес здесь не нужны
        form = {
            "product_id": product_id[:36],
            "quantity": quantity[:10],
            "idempotency_key": idempotency_key
            if re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", idempotency_key)
            else "",
        }
        return await render_catalog(request, db, selected, message, form, status)
    return RedirectResponse(f"/orders/{order.id}", 303)


async def orders_page(request, db, user, cursor, status, staff_queue=False):
    orders = await list_orders(db, user, 20, cursor, status)
    now = await db.scalar(select(func.clock_timestamp()))
    stores = {store.id: store.name for store in await list_stores(db)}
    next_url = None
    if orders.next_cursor:
        params = {"cursor": orders.next_cursor}
        if status:
            params["status"] = status
        next_url = request.url.path + "?" + urlencode(params)
    return page(
        request,
        "orders.html",
        {
            "orders": orders.items,
            "stores": stores,
            "next_url": next_url,
            "selected_status": status,
            "staff_queue": staff_queue,
            "now": now,
        },
    )


@router.get("/orders")
async def customer_orders(
    request: Request,
    cursor: str | None = Query(default=None, max_length=512),
    status: Literal["", "reserved", "confirmed", "cancelled", "expired"] | None = None,
    user: User = Depends(web_user),
    db: AsyncSession = Depends(get_db),
):
    return await orders_page(request, db, user, cursor, status or None)


@router.get("/staff")
async def staff_queue(
    request: Request,
    cursor: str | None = Query(default=None, max_length=512),
    user: User = Depends(web_user),
    db: AsyncSession = Depends(get_db),
):
    if user.role != "staff":
        raise ServiceError(403, "staff_required", "Раздел для сотрудников магазина")
    return await orders_page(request, db, user, cursor, "reserved", staff_queue=True)


@router.get("/orders/{order_id}")
async def order_page(
    request: Request,
    order_id: UUID,
    user: User = Depends(web_user),
    db: AsyncSession = Depends(get_db),
):
    return await render_order(request, db, user, order_id)


async def render_order(request, db, user, order_id, error=None, status_code=200):
    order = await read_order(db, order_id, user)
    store = await db.get(Store, order.store_id)
    now = await db.scalar(select(func.clock_timestamp()))
    return page(
        request,
        "order.html",
        {"order": order, "store_name": store.name, "now": now, "error": error},
        status_code,
    )


@router.post("/orders/{order_id}/cancel")
async def cancel_form(
    request: Request,
    order_id: UUID,
    csrf: str = Form(default=""),
    user: User = Depends(web_user),
    db: AsyncSession = Depends(get_db),
):
    verify_form(request, csrf)
    try:
        await transition(db, user, order_id, "cancelled")
    except ServiceError as error:
        if error.status_code != 409:
            raise
        return await render_order(request, db, user, order_id, error.message, 409)
    return RedirectResponse(f"/orders/{order_id}", 303)


@router.post("/orders/{order_id}/confirm")
async def confirm_form(
    request: Request,
    order_id: UUID,
    csrf: str = Form(default=""),
    user: User = Depends(web_user),
    db: AsyncSession = Depends(get_db),
):
    verify_form(request, csrf)
    try:
        await transition(db, user, order_id, "confirmed")
    except ServiceError as error:
        if error.status_code != 409:
            raise
        return await render_order(request, db, user, order_id, error.message, 409)
    return RedirectResponse(f"/orders/{order_id}", 303)


@router.get("/delivery")
async def delivery_page(
    request: Request,
    postcode: str | None = Query(default=None, pattern=r"^[0-9]{6}$"),
    user: User = Depends(web_user),
):
    results = await quotes_for_request(request, postcode) if postcode else None
    return page(
        request, "delivery.html", {"postcode": postcode or "", "quotes": results}
    )
