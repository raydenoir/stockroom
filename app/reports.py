from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import current_user
from app.database import get_db
from app.errors import ServiceError
from app.models import Order, OrderEvent, OrderItem, User
from app.schemas import SalesItem, SalesReport

router = APIRouter(prefix="/api/reports", tags=["reports"])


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
    rows = (
        (
            await db.execute(
                select(
                    OrderItem.product_id,
                    OrderItem.product_name,
                    func.sum(OrderItem.quantity).label("quantity"),
                    func.sum(OrderItem.price_minor * OrderItem.quantity).label(
                        "revenue_minor"
                    ),
                    select(func.count())
                    .select_from(issued)
                    .scalar_subquery()
                    .label("orders_count"),
                )
                .join(issued, issued.c.id == OrderItem.order_id)
                .group_by(OrderItem.product_id, OrderItem.product_name)
                .order_by(OrderItem.product_name, OrderItem.product_id)
            )
        )
        .mappings()
        .all()
    )
    items = [SalesItem.model_validate(row) for row in rows]
    return SalesReport(
        orders_count=rows[0]["orders_count"] if rows else 0,
        revenue_minor=sum(item.revenue_minor for item in items),
        items=items,
    )
