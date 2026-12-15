import json
import logging
import time
from datetime import timedelta
from hashlib import sha256

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import ServiceError
from app.models import Order, OrderEvent, OrderItem, Product, Stock, Store, User
from app.observability import request_id
from app.order_queries import read_order
from app.schemas import (
    OrderCreate,
    OrderEventRead,
    OrderItemRead,
    OrderRead,
)

logger = logging.getLogger(__name__)


async def replay_order(
    db: AsyncSession, order: Order, user: User, expected_hash: str
) -> OrderRead:
    if order.request_hash != expected_hash:
        raise ServiceError(
            409, "idempotency_conflict", "Ключ уже использован для другого заказа"
        )
    return await read_order(db, order.id, user)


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
