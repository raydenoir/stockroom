import asyncio
from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import func, select, text

from app.demo_data import PRODUCT_ID, STORE_ID
from app.models import Order, Stock
from tests.helpers.orders import create


@pytest.mark.parametrize("locked_table", ["stock", "orders"])
async def test_confirmation_rechecks_deadline_after_waiting_for_stock(
    client, database, actors, headers, locked_table
):
    order_id = await create(client, actors, headers)
    async with database.sessions() as db, db.begin():
        order = await db.get(Order, UUID(order_id))
        expires_at = await db.scalar(select(func.clock_timestamp())) + timedelta(
            seconds=2
        )
        order.expires_at = expires_at
    task = None
    try:
        async with database.sessions() as blocker, blocker.begin():
            statement = (
                select(Stock)
                .where(Stock.store_id == STORE_ID, Stock.product_id == PRODUCT_ID)
                .with_for_update()
            )
            if locked_table == "orders":
                statement = (
                    select(Order).where(Order.id == UUID(order_id)).with_for_update()
                )
            await blocker.scalar(statement)
            task = asyncio.create_task(
                client.post(
                    f"/api/orders/{order_id}/confirm", headers=headers(actors["staff"])
                )
            )
            async with database.sessions() as observer:
                async with asyncio.timeout(1.5):
                    while True:
                        await observer.execute(text("SELECT pg_stat_clear_snapshot()"))
                        waiting = await observer.scalar(
                            text(
                                "SELECT EXISTS (SELECT 1 FROM pg_stat_activity "
                                "WHERE datname = current_database() "
                                "AND wait_event_type = 'Lock' "
                                "AND query LIKE :pattern)"
                            ),
                            {"pattern": f"SELECT {locked_table}.%FOR UPDATE%"},
                        )
                        if waiting:
                            break
                        await asyncio.sleep(0.01)
                now = await observer.scalar(select(func.clock_timestamp()))
                assert now < expires_at
                await observer.execute(
                    text("SELECT pg_sleep(:delay)"),
                    {
                        "delay": max(0, (expires_at - now).total_seconds()) + 0.03,
                    },
                )
        response = await asyncio.wait_for(task, 3)
        assert response.status_code == 409
        async with database.sessions() as db:
            stock = await db.get(Stock, (STORE_ID, PRODUCT_ID))
            order = await db.get(Order, UUID(order_id))
            assert order.status == "expired"
            assert (stock.on_hand, stock.reserved) == (5, 0)
    finally:
        if task is not None:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
