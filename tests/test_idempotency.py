import asyncio

from sqlalchemy import func, select

from app.demo_data import PRODUCT_ID, SECOND_PRODUCT_ID, STORE_ID
from app.models import Order, Stock
from tests.helpers.orders import order_body


async def test_replay_returns_the_same_order_and_changed_body_conflicts(
    client, actors, headers
):
    key = headers(actors["buyer"])
    key["Idempotency-Key"] = "checkout-1"
    first = await client.post("/api/orders", json=order_body(), headers=key)
    replay = await client.post("/api/orders", json=order_body(), headers=key)
    changed = await client.post("/api/orders", json=order_body(2), headers=key)
    assert first.status_code == 201
    assert replay.status_code == 200
    assert replay.json()["id"] == first.json()["id"]
    assert changed.status_code == 409
    assert changed.json()["detail"]["code"] == "idempotency_conflict"


async def test_item_order_does_not_change_the_request_hash(client, actors, headers):
    key = headers(actors["buyer"])
    body = order_body()
    body["items"].append({"product_id": str(SECOND_PRODUCT_ID), "quantity": 1})
    first = await client.post("/api/orders", json=body, headers=key)
    body["items"].reverse()
    replay = await client.post("/api/orders", json=body, headers=key)
    assert replay.status_code == 200
    assert replay.json()["id"] == first.json()["id"]


async def test_key_is_scoped_to_customer(client, actors, headers):
    first_headers = {**headers(actors["buyer"]), "Idempotency-Key": "same-key"}
    second_headers = {**headers(actors["other_buyer"]), "Idempotency-Key": "same-key"}
    first = await client.post("/api/orders", json=order_body(), headers=first_headers)
    second = await client.post("/api/orders", json=order_body(), headers=second_headers)
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] != second.json()["id"]


async def test_concurrent_replays_create_one_reservation(
    client, database, actors, headers
):
    key = headers(actors["buyer"])
    barrier = asyncio.Barrier(10)

    async def send():
        await barrier.wait()
        return await client.post("/api/orders", json=order_body(), headers=key)

    responses = await asyncio.wait_for(asyncio.gather(*(send() for _ in range(10))), 10)
    assert [r.status_code for r in responses].count(201) == 1
    assert [r.status_code for r in responses].count(200) == 9
    assert len({r.json()["id"] for r in responses}) == 1
    async with database.sessions() as db:
        assert await db.scalar(select(func.count()).select_from(Order)) == 1
        stock = await db.get(Stock, (STORE_ID, PRODUCT_ID))
        assert stock.reserved == 1
