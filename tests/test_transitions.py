import asyncio
from datetime import timedelta
from uuid import UUID

from sqlalchemy import func, select

from app.demo_data import PRODUCT_ID, STORE_ID
from app.models import Order, OrderEvent, Stock
from tests.test_orders import order_body


async def create(client, actors, headers, quantity=1):
    response = await client.post(
        "/api/orders", json=order_body(quantity), headers=headers(actors["buyer"])
    )
    assert response.status_code == 201
    return response.json()["id"]


async def test_cancel_is_repeatable_and_releases_the_reserve(
    client, database, actors, headers
):
    order_id = await create(client, actors, headers, 2)
    url = f"/api/orders/{order_id}/cancel"
    first = await client.post(url, headers=headers(actors["buyer"]))
    second = await client.post(url, headers=headers(actors["buyer"]))
    assert first.status_code == second.status_code == 200
    assert [event["status"] for event in second.json()["history"]] == [
        "reserved",
        "cancelled",
    ]
    async with database.sessions() as db:
        stock = await db.get(Stock, (STORE_ID, PRODUCT_ID))
        assert (stock.on_hand, stock.reserved) == (5, 0)


async def test_confirmation_deducts_on_hand_once(client, database, actors, headers):
    order_id = await create(client, actors, headers, 2)
    for _ in range(2):
        response = await client.post(
            f"/api/orders/{order_id}/confirm", headers=headers(actors["staff"])
        )
        assert response.status_code == 200
    async with database.sessions() as db:
        stock = await db.get(Stock, (STORE_ID, PRODUCT_ID))
        assert (stock.on_hand, stock.reserved) == (3, 0)
        assert await db.scalar(select(func.count()).select_from(OrderEvent)) == 2


async def test_other_accounts_cannot_change_an_order(client, database, actors, headers):
    order_id = await create(client, actors, headers)
    attempts = [
        ("other_buyer", "cancel", 404),
        ("other_staff", "confirm", 404),
        ("buyer", "confirm", 403),
        ("staff", "cancel", 403),
    ]
    for actor, action, expected in attempts:
        response = await client.post(
            f"/api/orders/{order_id}/{action}", headers=headers(actors[actor])
        )
        assert response.status_code == expected
    async with database.sessions() as db:
        order = await db.get(Order, UUID(order_id))
        assert order.status == "reserved"


async def test_confirmation_and_cancellation_have_one_winner(
    client, database, actors, headers
):
    order_id = await create(client, actors, headers)
    barrier = asyncio.Barrier(2)

    async def send(actor, action):
        await barrier.wait()
        return await client.post(
            f"/api/orders/{order_id}/{action}", headers=headers(actors[actor])
        )

    responses = await asyncio.wait_for(
        asyncio.gather(send("buyer", "cancel"), send("staff", "confirm")), 5
    )
    assert sorted(r.status_code for r in responses) == [200, 409]
    async with database.sessions() as db:
        order = await db.get(Order, UUID(order_id))
        stock = await db.get(Stock, (STORE_ID, PRODUCT_ID))
        assert stock.reserved == 0
        assert stock.on_hand == (4 if order.status == "confirmed" else 5)
        assert await db.scalar(select(func.count()).select_from(OrderEvent)) == 2


async def test_late_confirmation_expires_and_releases_order(
    client, database, actors, headers
):
    order_id = await create(client, actors, headers)
    async with database.sessions() as db, db.begin():
        order = await db.get(Order, UUID(order_id))
        now = await db.scalar(select(func.clock_timestamp()))
        order.expires_at = now - timedelta(seconds=1)
    response = await client.post(
        f"/api/orders/{order_id}/confirm", headers=headers(actors["staff"])
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "reservation_expired"
    async with database.sessions() as db:
        order = await db.get(Order, UUID(order_id))
        stock = await db.get(Stock, (STORE_ID, PRODUCT_ID))
        assert order.status == "expired"
        assert stock.reserved == 0
