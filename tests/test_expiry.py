import asyncio
from datetime import timedelta
from uuid import UUID

from sqlalchemy import func, select

from app.demo_data import PRODUCT_ID, STORE_ID
from app.models import Order, OrderEvent, Stock
from app.worker import expire_reservations
from tests.test_transitions import create


async def make_due(database, order_id):
    async with database.sessions() as db, db.begin():
        order = await db.get(Order, UUID(order_id))
        now = await db.scalar(select(func.clock_timestamp()))
        order.expires_at = now - timedelta(seconds=1)


async def test_only_due_orders_are_released(client, database, actors, headers):
    order_id = await create(client, actors, headers)
    assert await expire_reservations(database) == 0
    await make_due(database, order_id)
    assert await expire_reservations(database) == 1
    assert await expire_reservations(database) == 0
    async with database.sessions() as db:
        stock = await db.get(Stock, (STORE_ID, PRODUCT_ID))
        assert (stock.on_hand, stock.reserved) == (5, 0)


async def test_two_scanners_release_each_order_once(client, database, actors, headers):
    for _ in range(5):
        await make_due(database, await create(client, actors, headers))
    counts = await asyncio.wait_for(
        asyncio.gather(expire_reservations(database), expire_reservations(database)),
        timeout=5,
    )
    assert sum(counts) == 5
    async with database.sessions() as db:
        stock = await db.get(Stock, (STORE_ID, PRODUCT_ID))
        assert stock.reserved == 0
        assert (
            await db.scalar(
                select(func.count())
                .select_from(OrderEvent)
                .where(OrderEvent.status == "expired")
            )
            == 5
        )


async def test_confirmation_racing_with_expiry_cannot_issue_an_expired_order(
    client, database, actors, headers
):
    order_id = await create(client, actors, headers)
    await make_due(database, order_id)
    response, _ = await asyncio.wait_for(
        asyncio.gather(
            client.post(
                f"/api/orders/{order_id}/confirm", headers=headers(actors["staff"])
            ),
            expire_reservations(database),
        ),
        timeout=5,
    )
    assert response.status_code == 409
    async with database.sessions() as db:
        order = await db.get(Order, UUID(order_id))
        stock = await db.get(Stock, (STORE_ID, PRODUCT_ID))
        assert order.status == "expired"
        assert (stock.on_hand, stock.reserved) == (5, 0)
        assert await db.scalar(select(func.count()).select_from(OrderEvent)) == 2
