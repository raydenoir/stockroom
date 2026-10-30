from uuid import UUID

from sqlalchemy import func, select

from app.demo_data import PRODUCT_ID, STORE_ID
from app.models import Order, Stock
from tests.helpers.orders import order_body
from tests.web_helpers import form_fields, login


async def test_anonymous_visitor_is_redirected_to_login(client):
    response = await client.get("/")
    assert response.status_code == 303
    assert response.headers["Location"] == "/login"


async def test_customer_can_reserve_and_cancel_from_html_forms(
    client, database, actors
):
    await login(client)
    catalog = await client.get("/")
    assert catalog.status_code == 200
    fields = form_fields(catalog)
    response = await client.post(
        "/reserve",
        data={
            "csrf": fields["csrf"],
            "store_id": str(STORE_ID),
            "product_id": str(PRODUCT_ID),
            "quantity": "2",
            "idempotency_key": fields["idempotency_key"],
        },
    )
    assert response.status_code == 303
    location = response.headers["Location"]
    detail = await client.get(location)
    assert "Зарезервирован" in detail.text
    response = await client.post(
        location + "/cancel", data={"csrf": form_fields(detail)["csrf"]}
    )
    assert response.status_code == 303
    async with database.sessions() as db:
        stock = await db.get(Stock, (STORE_ID, PRODUCT_ID))
        assert stock.reserved == 0


async def test_staff_can_issue_an_order_from_the_queue(
    client, database, actors, headers
):
    response = await client.post(
        "/api/orders", json=order_body(), headers=headers(actors["buyer"])
    )
    order_id = response.json()["id"]
    await login(client, "staff")
    assert (await client.get("/")).headers["Location"] == "/staff"
    queue = await client.get("/staff")
    assert f"/orders/{order_id}" in queue.text
    response = await client.post(
        f"/orders/{order_id}/confirm", data={"csrf": form_fields(queue)["csrf"]}
    )
    assert response.status_code == 303
    async with database.sessions() as db:
        order = await db.get(Order, UUID(order_id))
        assert order.status == "confirmed"


async def test_bad_form_token_does_not_change_stock(client, database, actors):
    await login(client)
    response = await client.post(
        "/reserve",
        data={
            "csrf": "wrong",
            "store_id": str(STORE_ID),
            "product_id": str(PRODUCT_ID),
            "quantity": "1",
            "idempotency_key": "csrf-test",
        },
    )
    assert response.status_code == 403
    async with database.sessions() as db:
        assert await db.scalar(select(func.count()).select_from(Order)) == 0


async def test_html_order_page_does_not_reveal_another_customers_order(
    client, actors, headers
):
    response = await client.post(
        "/api/orders", json=order_body(), headers=headers(actors["buyer"])
    )
    await login(client, "buyer-two")
    page = await client.get("/orders/" + response.json()["id"])
    assert page.status_code == 404
    assert "Клавиатура" not in page.text
