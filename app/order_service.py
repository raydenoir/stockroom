import json
import logging
import time
from datetime import timedelta
from hashlib import sha256
from uuid import UUID

from sqlalchemy import Select, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.errors import ServiceError
from app.models import Order, OrderEvent, OrderItem, Product, Stock, Store, User
from app.observability import request_id
from app.pagination import decode_cursor, encode_cursor
from app.schemas import (
    OrderCreate,
    OrderEventRead,
    OrderItemRead,
    OrderPage,
    OrderRead,
    OrderStatus,
    OrderSummary,
    OrderTarget,
)

logger = logging.getLogger(__name__)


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


async def replay_order(
    db: AsyncSession, order: Order, user: User, expected_hash: str
) -> OrderRead:
    if order.request_hash != expected_hash:
        raise ServiceError(
            409, "idempotency_conflict", "Ключ уже использован для другого заказа"
        )
    return await read_order(db, order.id, user)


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


def request_hash(data: OrderCreate) -> str:
    body = data.model_dump(mode="json")
    body["items"] = sorted(body["items"], key=lambda item: item["product_id"])
    return sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


async def reserve(
    db: AsyncSession,
    user: User,
    data: OrderCreate,
    reservation_seconds: int,
    idempotency_key: str,
) -> tuple[OrderRead, bool]:
    if user.role != "customer":
        raise ServiceError(403, "customer_required", "Заказы оформляет покупатель")
    expected_hash = request_hash(data)
    async with db.begin():
        existing = await db.scalar(
            select(Order).where(
                Order.user_id == user.id, Order.idempotency_key == idempotency_key
            )
        )
        if existing is not None:
            return await replay_order(db, existing, user, expected_hash), False
        if await db.get(Store, data.store_id) is None:
            raise ServiceError(404, "store_not_found", "Магазин не найден")
        now = await db.scalar(select(func.clock_timestamp()))
        # оставляем выбор победителя уникальному ограничению в базе
        order = await db.scalar(
            insert(Order)
            .values(
                user_id=user.id,
                store_id=data.store_id,
                status="reserved",
                created_at=now,
                expires_at=now + timedelta(seconds=reservation_seconds),
                total_minor=0,
                idempotency_key=idempotency_key,
                request_hash=expected_hash,
            )
            .on_conflict_do_nothing(index_elements=["user_id", "idempotency_key"])
            .returning(Order)
        )
        if order is None:
            # после ожидания ON CONFLICT новый SELECT видит commit победителя
            existing = await db.scalar(
                select(Order).where(
                    Order.user_id == user.id, Order.idempotency_key == idempotency_key
                )
            )
            return await replay_order(db, existing, user, expected_hash), False
        quantities = {item.product_id: item.quantity for item in data.items}
        # блокируем остатки в одном порядке, чтобы не замкнуть ожидание двух заказов
        lock_started = time.perf_counter()
        rows = (
            await db.execute(
                select(Stock, Product)
                .join(Product, Product.id == Stock.product_id)
                .where(
                    Stock.store_id == data.store_id, Stock.product_id.in_(quantities)
                )
                .order_by(Stock.product_id)
                .with_for_update(of=Stock)
            )
        ).all()
        logger.info(
            "request_id=%s store_id=%s stock_lock_query_ms=%.2f",
            request_id.get(),
            data.store_id,
            (time.perf_counter() - lock_started) * 1000,
        )
        if len(rows) != len(quantities):
            raise ServiceError(404, "product_not_found", "Товар не найден в магазине")
        for stock, product in rows:
            if stock.on_hand - stock.reserved < quantities[product.id]:
                raise ServiceError(409, "out_of_stock", "Недостаточно товара")
        now = await db.scalar(select(func.clock_timestamp()))
        order.expires_at = now + timedelta(seconds=reservation_seconds)
        order.total_minor = sum(
            product.price_minor * quantities[product.id] for _, product in rows
        )
        items = []
        for stock, product in rows:
            quantity = quantities[product.id]
            stock.reserved += quantity
            items.append(
                OrderItem(
                    order_id=order.id,
                    product_id=product.id,
                    product_name=product.name,
                    quantity=quantity,
                    price_minor=product.price_minor,
                )
            )
        event = OrderEvent(
            order_id=order.id, status="reserved", occurred_at=now, actor_id=user.id
        )
        db.add_all([*items, event])
        await db.flush()
        # У нового заказа все позиции уже отсортированы по product_id.
        # После flush известен и ID события. Повторный запрос читает состояние из БД.
        result = OrderRead(
            id=order.id,
            user_id=order.user_id,
            store_id=order.store_id,
            status=order.status,
            created_at=order.created_at,
            expires_at=order.expires_at,
            total_minor=order.total_minor,
            items=[OrderItemRead.model_validate(item) for item in items],
            history=[OrderEventRead.model_validate(event)],
        )
    return result, True


async def _finish_order(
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
            actual = await _finish_order(db, order, target, user.id)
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
