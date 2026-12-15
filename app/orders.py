from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import current_user
from app.database import get_db
from app.models import User
from app.order_queries import list_orders, read_order
from app.order_service import reserve
from app.order_transitions import transition
from app.schemas import (
    ErrorResponse,
    OrderCreate,
    OrderPage,
    OrderRead,
    ValidationResponse,
)

router = APIRouter(
    prefix="/api/orders",
    tags=["orders"],
    responses={
        401: {
            "model": ErrorResponse,
            "description": "Требуется действующий Bearer JWT",
        },
        403: {"model": ErrorResponse, "description": "Действие недоступно роли"},
        404: {"model": ErrorResponse, "description": "Объект не найден или недоступен"},
        409: {
            "model": ErrorResponse,
            "description": "Конфликт ключа, наличия или состояния заказа",
        },
        422: {
            "model": ErrorResponse | ValidationResponse,
            "description": "Некорректные данные",
        },
        503: {
            "model": ErrorResponse,
            "description": (
                "База недоступна или исчерпан бюджет ожидания, повторите прежний ключ"
            ),
        },
    },
)


@router.get("", response_model=OrderPage, summary="Свои заказы или очередь магазина")
async def get_orders(
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=512),
    status: Literal["reserved", "confirmed", "cancelled", "expired"] | None = None,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    return await list_orders(db, user, limit, cursor, status)


@router.post(
    "",
    response_model=OrderRead,
    status_code=201,
    summary="Зарезервировать товары",
    description=(
        "Ключ ограничен покупателем. Порядок позиций не важен. "
        "Повтор возвращает существующий заказ в текущем состоянии, включая конечное. "
        "Неуспешная транзакция ключ не занимает."
    ),
    responses={
        200: {
            "model": OrderRead,
            "description": "Повтор с эквивалентным телом, тот же ID",
            "headers": {
                "Location": {
                    "schema": {"type": "string"},
                    "description": "Адрес существующего заказа",
                }
            },
        },
        201: {
            "model": OrderRead,
            "description": "Заказ и резерв созданы",
            "headers": {
                "Location": {
                    "schema": {"type": "string"},
                    "description": "Адрес созданного заказа",
                }
            },
        },
    },
)
async def create_order(
    data: OrderCreate,
    request: Request,
    response: Response,
    idempotency_key: str = Header(
        alias="Idempotency-Key",
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9._:-]+$",
        description=(
            "Уникальный ключ попытки покупателя. "
            "Для безопасного повтора сохраните ключ и тело запроса."
        ),
    ),
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    order, created = await reserve(
        db, user, data, request.app.state.settings.reservation_seconds, idempotency_key
    )
    response.status_code = 201 if created else 200
    response.headers["Location"] = f"/api/orders/{order.id}"
    return order


@router.get("/{order_id}", response_model=OrderRead, summary="Заказ и его позиции")
async def get_order(
    order_id: UUID,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    return await read_order(db, order_id, user)


@router.post(
    "/{order_id}/cancel", response_model=OrderRead, summary="Отменить свой заказ"
)
async def cancel_order(
    order_id: UUID,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    return await transition(db, user, order_id, "cancelled")


@router.post(
    "/{order_id}/confirm", response_model=OrderRead, summary="Подтвердить выдачу"
)
async def confirm_order(
    order_id: UUID,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    return await transition(db, user, order_id, "confirmed")
