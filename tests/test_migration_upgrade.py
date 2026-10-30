import asyncio
import os
import sys
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.orm import selectinload

from app.demo_data import PRODUCT_ID, STORE_ID
from app.models import Order, Stock
from tests.conftest import ROOT, TEST_URL


async def migrate(*args):
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "alembic",
        *args,
        cwd=ROOT,
        env={**os.environ, "DATABASE_URL": TEST_URL},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    output = await asyncio.wait_for(process.communicate(), 30)
    assert process.returncode == 0, output


async def test_upgrade_nonempty_old_schema_preserves_positions_and_balance(
    database, actors
):
    order_id, item_id = uuid4(), uuid4()
    try:
        await database.engine.dispose()
        await migrate("downgrade", "7ae124f08c33")
        async with database.engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO orders (id, user_id, store_id, status, created_at, "
                    "expires_at, total_minor) VALUES (:id, :user, :store, 'reserved', "
                    "now(), now() + interval '15 minutes', 350000)"
                ),
                {"id": order_id, "user": actors["buyer"].id, "store": STORE_ID},
            )
            await connection.execute(
                text(
                    "INSERT INTO order_items (id, order_id, product_id, product_name, "
                    "quantity, price_minor) VALUES "
                    "(:id, :order, :product, 'Клавиатура', 1, 350000)"
                ),
                {"id": item_id, "order": order_id, "product": PRODUCT_ID},
            )
            await connection.execute(
                text(
                    "UPDATE stock SET reserved = 1 "
                    "WHERE store_id = :store AND product_id = :product"
                ),
                {"store": STORE_ID, "product": PRODUCT_ID},
            )
        await database.engine.dispose()
        await migrate("upgrade", "head")
        async with database.sessions() as db:
            order = await db.scalar(
                select(Order)
                .where(Order.id == order_id)
                .options(selectinload(Order.items), selectinload(Order.history))
            )
            assert order.idempotency_key == "legacy-" + str(order_id)
            assert len(order.items) == len(order.history) == 1
            assert order.items[0].quantity == 1
            assert order.history[0].status == "reserved"
            stock = await db.get(Stock, (STORE_ID, PRODUCT_ID))
            assert (stock.on_hand, stock.reserved) == (5, 1)
        # откатываем только индексную ревизию, не обещаем вернуть удалённые таблицы
        await migrate("downgrade", "c1e7af29b650")
        await migrate("upgrade", "head")
        await migrate("check")
    finally:
        await database.engine.dispose()
        await migrate("upgrade", "head")
