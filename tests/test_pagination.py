from sqlalchemy import event, func, select, update

from app.demo_data import STORE_ID
from app.models import Order, Stock
from tests.helpers.orders import order_body


async def test_equal_timestamps_have_stable_pages_and_no_foreign_orders(
    client, database, actors, headers
):
    async with database.sessions() as db, db.begin():
        await db.execute(
            update(Stock).where(Stock.store_id == STORE_ID).values(on_hand=30)
        )
    created = []
    for _ in range(10):
        response = await client.post(
            "/api/orders", json=order_body(), headers=headers(actors["buyer"])
        )
        created.append(response.json()["id"])
    await client.post(
        "/api/orders", json=order_body(), headers=headers(actors["other_buyer"])
    )
    async with database.sessions() as db, db.begin():
        now = await db.scalar(select(func.clock_timestamp()))
        await db.execute(update(Order).values(created_at=now))
    seen = []
    cursor = None
    for _ in range(5):
        params = {"limit": 3}
        if cursor:
            params["cursor"] = cursor
        response = await client.get(
            "/api/orders", params=params, headers=headers(actors["buyer"])
        )
        assert response.status_code == 200
        page = response.json()
        seen.extend(order["id"] for order in page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == sorted(created, reverse=True)
    assert len(set(seen)) == 10
    other_store = await client.get(
        "/api/orders", headers=headers(actors["other_staff"])
    )
    assert other_store.json()["items"] == []


async def test_order_items_do_not_add_one_query_per_order(
    client, application, database, actors, headers
):
    for _ in range(5):
        await client.post(
            "/api/orders", json=order_body(), headers=headers(actors["buyer"])
        )
    statements = []

    def capture(connection, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    engine = application.state.database.engine.sync_engine
    event.listen(engine, "before_cursor_execute", capture)
    try:
        counts = []
        for limit in (1, 5):
            statements.clear()
            response = await client.get(
                "/api/orders", params={"limit": limit}, headers=headers(actors["buyer"])
            )
            assert response.status_code == 200
            assert all(order["items"] for order in response.json()["items"])
            counts.append(len(statements))
        assert counts[0] == counts[1] == 3
    finally:
        event.remove(engine, "before_cursor_execute", capture)


async def test_invalid_cursor_is_a_validation_error(client, actors, headers):
    response = await client.get(
        "/api/orders",
        params={"cursor": "not-a-cursor"},
        headers=headers(actors["buyer"]),
    )
    assert response.status_code == 422
