from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import select

from app.demo_data import PRODUCT_ID, SECOND_PRODUCT_ID, STORE_ID
from app.models import Order, Stock
from app.seed import seed
from app.worker import expire_reservations
from tests.helpers.invariants import assert_balances
from tests.helpers.orders import create, make_due, order_body


async def test_mixed_actions_preserve_global_reserve_and_seed_does_not_reset_it(
    client, database, actors, headers
):
    first = await create(client, actors, headers)
    second = await create(client, actors, headers)
    third = await create(client, actors, headers)
    await client.post(f"/api/orders/{first}/confirm", headers=headers(actors["staff"]))
    await client.post(f"/api/orders/{second}/cancel", headers=headers(actors["buyer"]))
    await make_due(database, third)
    await assert_balances(database)
    async with database.sessions() as db:
        stock = await db.get(Stock, (STORE_ID, PRODUCT_ID))
        before = (stock.on_hand, stock.reserved)
    await seed(database)
    async with database.sessions() as db:
        stock = await db.get(Stock, (STORE_ID, PRODUCT_ID))
        assert (stock.on_hand, stock.reserved) == before == (4, 1)
    assert await expire_reservations(database) == 1
    await assert_balances(database)


async def test_worker_processes_backlog_while_one_stock_is_blocked(
    client, database, actors, headers
):
    first = await create(client, actors, headers)
    await make_due(database, first)
    for _ in range(5):
        created = await client.post(
            "/api/orders",
            json=order_body(product_id=SECOND_PRODUCT_ID),
            headers=headers(actors["buyer"]),
        )
        await make_due(database, created.json()["id"])
    # делаем заблокированный заказ первым, чтобы проверить обход препятствия
    async with database.sessions() as db, db.begin():
        order = await db.get(Order, UUID(first))
        order.expires_at -= timedelta(minutes=1)
    async with database.sessions() as blocker, blocker.begin():
        await blocker.scalar(
            select(Stock)
            .where(Stock.store_id == STORE_ID, Stock.product_id == PRODUCT_ID)
            .with_for_update()
        )
        assert await expire_reservations(database, limit=3) == 2
        assert await expire_reservations(database, limit=10) == 3
    assert await expire_reservations(database, limit=3) == 1
    assert await expire_reservations(database) == 0
    await assert_balances(database)


@pytest.mark.parametrize("role", ["buyer", "other_buyer", "staff", "other_staff"])
async def test_role_operation_matrix(client, database, actors, headers, role):
    order_id = await create(client, actors, headers)
    location = f"/api/orders/{order_id}"
    expected = {
        "buyer": (200, 403, 200),
        "other_buyer": (404, 403, 404),
        "staff": (200, 200, 403),
        "other_staff": (404, 404, 403),
    }[role]
    auth = headers(actors[role])
    listing = await client.get("/api/orders", headers=auth)
    assert (order_id in {row["id"] for row in listing.json()["items"]}) == (
        role in {"buyer", "staff"}
    )
    for (method, suffix), status in zip(
        [("GET", ""), ("POST", "/confirm"), ("POST", "/cancel")], expected
    ):
        assert (
            await client.request(method, location + suffix, headers=auth)
        ).status_code == status
        await assert_balances(database)
