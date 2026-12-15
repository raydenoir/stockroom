"""Complete, cancel or expire a reservation with the same stock lock order."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.errors import ServiceError
from app.models import Order, OrderEvent, Stock, User
from app.order_queries import read_order, visible_orders
from app.schemas import OrderRead, OrderStatus, OrderTarget


async def finish_locked_order(
    db: AsyncSession,
    order: Order,
    status: OrderStatus,
    actor_id: UUID | None,
) -> OrderStatus:
    """меняем остатки и журнал вместе, заказ к этому моменту уже заблокирован"""
    quantities = {item.product_id: item.quantity for item in order.items}
    stocks = (
        await db.scalars(
            select(Stock)
            .where(Stock.store_id == order.store_id, Stock.product_id.in_(quantities))
            .order_by(Stock.product_id)
            .with_for_update()
        )
    ).all()
    if len(stocks) != len(quantities):
        raise RuntimeError("order stock rows are missing")
    # проверяем срок после ожидания и заказа, и всех нужных остатков
    now = await db.scalar(select(func.clock_timestamp()))
    if status in {"confirmed", "cancelled"} and now >= order.expires_at:
        status, actor_id = "expired", None
    for stock in stocks:
        quantity = quantities[stock.product_id]
        stock.reserved -= quantity
        if status == "confirmed":
            stock.on_hand -= quantity
    order.status = status
    db.add(
        OrderEvent(order_id=order.id, status=status, occurred_at=now, actor_id=actor_id)
    )
    return status


async def transition(
    db: AsyncSession, user: User, order_id: UUID, target: OrderTarget
) -> OrderRead:
    required_role = "staff" if target == "confirmed" else "customer"
    if user.role != required_role:
        raise ServiceError(403, "role_required", "Действие недоступно этой роли")
    expired_conflict = False
    async with db.begin():
        order = await db.scalar(
            visible_orders(user)
            .where(Order.id == order_id)
            .options(selectinload(Order.items))
            .with_for_update(of=Order)
        )
        if order is None:
            raise ServiceError(404, "order_not_found", "Заказ не найден")
        if order.status == "reserved":
            actual = await finish_locked_order(db, order, target, user.id)
            expired_conflict = target == "confirmed" and actual == "expired"
        elif order.status == "expired" and target == "cancelled":
            pass
        elif order.status != target:
            code = (
                "reservation_expired"
                if order.status == "expired"
                else "order_not_reserved"
            )
            raise ServiceError(409, code, "Заказ уже завершён")
        await db.flush()
        result = await read_order(db, order.id, user)
    if expired_conflict:
        # возвращаем конфликт после commit, чтобы не откатить освобождение резерва
        raise ServiceError(409, "reservation_expired", "Срок резерва истёк")
    return result
