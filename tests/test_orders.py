from uuid import UUID, uuid4

from sqlalchemy import func, select

from app.demo_data import PRODUCT_ID, SECOND_PRODUCT_ID, STORE_ID
from app.models import Order, OrderEvent, OrderItem, Product, Stock
from tests.helpers.orders import order_body


async def test_reserve_stock_and_snapshot_price(client, database, actors, headers):
    response = await client.post(
        "/api/orders", json=order_body(2), headers=headers(actors["buyer"])
    )
    assert response.status_code == 201
    order = response.json()
    assert order["total_minor"] == 700000
    async with database.sessions() as db, db.begin():
        product = await db.get(Product, PRODUCT_ID)
        product.price_minor = 999999
        product.name = "Новое название"
        stock = await db.get(Stock, (STORE_ID, PRODUCT_ID))
        assert stock.reserved == 2
        assert stock.on_hand == 5
    detail = await client.get(
        response.headers["Location"], headers=headers(actors["buyer"])
    )
    assert detail.json()["items"][0]["price_minor"] == 350000
    assert detail.json()["items"][0]["product_name"] == "Клавиатура"
    assert UUID(order["id"])


async def test_created_snapshot_matches_read_and_replay(client, actors, headers):
    body = order_body(2)
    body["items"].insert(0, {"product_id": str(SECOND_PRODUCT_ID), "quantity": 1})
    auth = headers(actors["buyer"])
    created = await client.post("/api/orders", json=body, headers=auth)
    assert created.status_code == 201
    detail = await client.get(created.headers["Location"], headers=auth)
    body["items"].reverse()
    replay = await client.post("/api/orders", json=body, headers=auth)
    assert detail.status_code == replay.status_code == 200
    assert created.json() == detail.json() == replay.json()
    assert [i["product_id"] for i in created.json()["items"]] == [
        str(PRODUCT_ID),
        str(SECOND_PRODUCT_ID),
    ]


async def test_insufficient_second_item_rolls_back_the_whole_order(
    client, database, actors, headers
):
    body = order_body(2)
    body["items"].append({"product_id": str(SECOND_PRODUCT_ID), "quantity": 6})
    response = await client.post(
        "/api/orders", json=body, headers=headers(actors["buyer"])
    )
    assert response.status_code == 409
    async with database.sessions() as db:
        assert await db.scalar(select(func.count()).select_from(Order)) == 0
        assert await db.scalar(select(func.count()).select_from(OrderItem)) == 0
        assert await db.scalar(select(func.count()).select_from(OrderEvent)) == 0
        stock = await db.get(Stock, (STORE_ID, PRODUCT_ID))
        assert stock.reserved == 0


async def test_order_is_visible_to_owner_and_own_store_staff(client, actors, headers):
    response = await client.post(
        "/api/orders", json=order_body(), headers=headers(actors["buyer"])
    )
    url = response.headers["Location"]
    assert (await client.get(url, headers=headers(actors["staff"]))).status_code == 200
    for name in ("other_buyer", "other_staff"):
        assert (await client.get(url, headers=headers(actors[name]))).status_code == 404
    assert (
        await client.get(f"/api/orders/{uuid4()}", headers=headers(actors["buyer"]))
    ).status_code == 404


async def test_staff_cannot_reserve_as_a_customer(client, actors, headers):
    response = await client.post(
        "/api/orders", json=order_body(), headers=headers(actors["staff"])
    )
    assert response.status_code == 403
