import json
from datetime import timedelta
from hashlib import sha256
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.errors import ServiceError
from app.models import Order, OrderItem, Product, Stock, Store, User
from app.schemas import OrderCreate, OrderRead


def visible_orders(user: User):
    statement = select(Order)
    if user.role == "customer":
        return statement.where(Order.user_id == user.id)
    return statement.where(Order.store_id == user.store_id)


async def read_order(db: AsyncSession, order_id: UUID, user: User) -> OrderRead:
    order = await db.scalar(
        visible_orders(user)
        .where(Order.id == order_id)
        .options(selectinload(Order.items))
    )
    if order is None:
        raise ServiceError(404, "order_not_found", "Заказ не найден")
    return OrderRead.model_validate(order)


async def reserve(
    db: AsyncSession,
    user: User,
    data: OrderCreate,
    reservation_seconds: int,
    idempotency_key: str,
) -> tuple[OrderRead, bool]:
    if user.role != "customer":
        raise ServiceError(403, "customer_required", "Заказы оформляет покупатель")
    async with db.begin():
        if await db.get(Store, data.store_id) is None:
            raise ServiceError(404, "store_not_found", "Магазин не найден")
        body = data.model_dump(mode="json")
        body["items"] = sorted(body["items"], key=lambda item: item["product_id"])
        request_hash = sha256(
            json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        now = await db.scalar(select(func.clock_timestamp()))
        # при гонке один запрос вставляет заказ, остальные ждут его транзакцию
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
                request_hash=request_hash,
            )
            .on_conflict_do_nothing(index_elements=["user_id", "idempotency_key"])
            .returning(Order)
        )
        if order is None:
            existing = await db.scalar(
                select(Order).where(
                    Order.user_id == user.id, Order.idempotency_key == idempotency_key
                )
            )
            if existing.request_hash != request_hash:
                raise ServiceError(
                    409,
                    "idempotency_conflict",
                    "Ключ уже использован для другого заказа",
                )
            return await read_order(db, existing.id, user), False
        quantities = {item.product_id: item.quantity for item in data.items}
        # блокируем остатки в одном порядке, чтобы не замкнуть ожидание двух заказов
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
        for stock, product in rows:
            quantity = quantities[product.id]
            stock.reserved += quantity
            db.add(
                OrderItem(
                    order_id=order.id,
                    product_id=product.id,
                    product_name=product.name,
                    quantity=quantity,
                    price_minor=product.price_minor,
                )
            )
        await db.flush()
        result = await read_order(db, order.id, user)
    return result, True
