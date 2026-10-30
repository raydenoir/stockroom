import asyncio

import httpx
import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from app.demo_data import PRODUCT_ID, SECOND_PRODUCT_ID, STORE_ID
from app.models import Order, OrderItem, Stock
from tests.helpers.orders import order_body


async def test_twenty_buyers_reserve_exactly_five_items(
    application, database, actors, headers
):
    barrier = asyncio.Barrier(20)

    async def buy(user):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application), base_url="http://test"
        ) as client:
            await barrier.wait()
            return await client.post(
                "/api/orders", json=order_body(), headers=headers(user)
            )

    responses = await asyncio.wait_for(
        asyncio.gather(*(buy(user) for user in actors["race_buyers"])), timeout=10
    )
    assert [r.status_code for r in responses].count(201) == 5
    assert [r.status_code for r in responses].count(409) == 15
    assert all(
        r.json()["detail"]["code"] == "out_of_stock"
        for r in responses
        if r.status_code == 409
    )
    async with database.sessions() as db:
        stock = await db.get(Stock, (STORE_ID, PRODUCT_ID))
        assert (stock.on_hand, stock.reserved) == (5, 5)
        assert await db.scalar(select(func.count()).select_from(Order)) == 5
        assert await db.scalar(select(func.sum(OrderItem.quantity))) == 5


async def test_opposite_item_order_does_not_deadlock(client, database, actors, headers):
    first = order_body()
    first["items"].append({"product_id": str(SECOND_PRODUCT_ID), "quantity": 1})
    second = {**first, "items": list(reversed(first["items"]))}
    responses = await asyncio.wait_for(
        asyncio.gather(
            client.post("/api/orders", json=first, headers=headers(actors["buyer"])),
            client.post(
                "/api/orders", json=second, headers=headers(actors["other_buyer"])
            ),
        ),
        timeout=5,
    )
    assert [r.status_code for r in responses] == [201, 201]
    async with database.sessions() as db:
        stocks = (
            await db.scalars(select(Stock).where(Stock.store_id == STORE_ID))
        ).all()
        assert [stock.reserved for stock in stocks] == [2, 2]


async def test_database_rejects_a_broken_stock_balance(database, actors):
    with pytest.raises(IntegrityError):
        async with database.sessions() as db, db.begin():
            await db.execute(
                update(Stock)
                .where(Stock.store_id == STORE_ID, Stock.product_id == PRODUCT_ID)
                .values(reserved=6)
            )
