from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import current_user
from app.database import get_db
from app.errors import ServiceError
from app.models import Order, OrderEvent, OrderItem, User
from app.schemas import ErrorResponse, SalesItem, SalesReport, ValidationResponse

router = APIRouter(
    prefix="/api/reports",
    tags=["reports"],
    responses={
        401: {"model": ErrorResponse, "description": "Требуется Bearer JWT"},
        403: {"model": ErrorResponse, "description": "Требуется сотрудник магазина"},
        422: {
            "model": ErrorResponse | ValidationResponse,
            "description": "Некорректные данные или период",
        },
        503: {"model": ErrorResponse, "description": "База временно недоступна"},
    },
)


@router.get("/operations", summary="Состояние резервов своего магазина")
async def operations(
    request: Request,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    if user.role != "staff":
        raise ServiceError(403, "staff_required", "Раздел доступен сотрудникам")
    now = await db.scalar(select(func.clock_timestamp()))
    reserved, overdue, oldest = (
        await db.execute(
            select(
                func.count(Order.id),
                func.count(Order.id).filter(Order.expires_at <= now),
                func.min(Order.expires_at).filter(Order.expires_at <= now),
            ).where(Order.store_id == user.store_id, Order.status == "reserved")
        )
    ).one()
    return {
        "reserved_orders": reserved,
        "overdue_orders": overdue,
        "oldest_overdue_seconds": round(max(0, (now - oldest).total_seconds()), 3)
        if oldest
        else 0,
        "quote_outcomes": {
            name: dict(counts)
            for name, counts in request.app.state.quotes.outcomes.items()
        },
    }


@router.get(
    "/sales", response_model=SalesReport, summary="Выданные заказы своего магазина"
)
async def sales(
    since: datetime,
    until: datetime,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    if user.role != "staff":
        raise ServiceError(403, "staff_required", "Отчёт доступен сотрудникам")
    if since.tzinfo is None or until.tzinfo is None:
        raise ServiceError(422, "timezone_required", "Укажите часовой пояс дат")
    if until <= since or until - since > timedelta(days=366):
        raise ServiceError(
            422, "invalid_period", "Укажите положительный период до 366 дней"
        )
    conditions = (
        Order.store_id == user.store_id,
        Order.status == "confirmed",
        OrderEvent.status == "confirmed",
        OrderEvent.occurred_at >= since,
        OrderEvent.occurred_at < until,
    )
    # читаем и заказы, и позиции одним снимком одного SQL-оператора
    issued = (
        select(Order.id)
        .join(OrderEvent, OrderEvent.order_id == Order.id)
        .where(*conditions)
        .cte("issued")
    )
    # считаем заказы до соединения с позициями, чтобы не умножить count
    statement = (
        select(
            OrderItem.product_id,
            OrderItem.product_name,
            func.sum(OrderItem.quantity).label("quantity"),
            func.sum(OrderItem.price_minor * OrderItem.quantity).label("revenue_minor"),
            select(func.count())
            .select_from(issued)
            .scalar_subquery()
            .label("orders_count"),
        )
        .join(issued, issued.c.id == OrderItem.order_id)
        .group_by(OrderItem.product_id, OrderItem.product_name)
        .order_by(OrderItem.product_name, OrderItem.product_id)
    )
    rows = (await db.execute(statement)).mappings().all()
    items = [SalesItem.model_validate(row) for row in rows]
    return SalesReport(
        orders_count=rows[0]["orders_count"] if rows else 0,
        revenue_minor=sum(item.revenue_minor for item in items),
        items=items,
    )
