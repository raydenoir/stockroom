import secrets
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import jwt
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from app.auth import authenticate, create_token, user_from_token
from app.errors import ServiceError
from app.models import User

router = APIRouter(include_in_schema=False)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
SESSION_COOKIE = "stockroom_session"
CSRF_COOKIE = "stockroom_csrf"


def money(value):
    whole = f"{value // 100:,}".replace(",", " ")
    return f"{whole},{value % 100:02d} ₽"


templates.env.filters["money"] = money
templates.env.filters["timestamp"] = lambda value: value.strftime("%d.%m.%Y %H:%M UTC")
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
        return page(request, "login.html", {"error": error.message}, error.status_code)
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
