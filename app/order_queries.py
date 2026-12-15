"""Order visibility and projections shared by the API and the web UI."""

from uuid import UUID

from sqlalchemy import Select, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.errors import ServiceError
from app.models import Order, User
from app.pagination import decode_cursor, encode_cursor
from app.schemas import OrderPage, OrderRead, OrderSummary


def visible_orders(user: User) -> Select[tuple[Order]]:
    statement = select(Order)
    if user.role == "customer":
        return statement.where(Order.user_id == user.id)
    return statement.where(Order.store_id == user.store_id)


async def read_order(db: AsyncSession, order_id: UUID, user: User) -> OrderRead:
    order = await db.scalar(
        visible_orders(user)
        .where(Order.id == order_id)
        .options(selectinload(Order.items), selectinload(Order.history))
        .execution_options(populate_existing=True)
    )
    if order is None:
        raise ServiceError(404, "order_not_found", "Заказ не найден")
    return OrderRead.model_validate(order)


async def list_orders(
    db: AsyncSession,
    user: User,
    limit: int = 20,
    cursor: str | None = None,
    status: str | None = None,
) -> OrderPage:
    statement = visible_orders(user)
    if status is not None:
        statement = statement.where(Order.status == status)
    if cursor:
        created_at, order_id = decode_cursor(cursor)
        statement = statement.where(
            tuple_(Order.created_at, Order.id) < (created_at, order_id)
        )
    orders = list(
        await db.scalars(
            statement.order_by(Order.created_at.desc(), Order.id.desc())
            .limit(limit + 1)
            .options(selectinload(Order.items))
        )
    )
    page = orders[:limit]
    next_cursor = None
    if len(orders) > limit:
        next_cursor = encode_cursor(page[-1].created_at, page[-1].id)
    return OrderPage(
        items=[OrderSummary.model_validate(order) for order in page],
        next_cursor=next_cursor,
    )
