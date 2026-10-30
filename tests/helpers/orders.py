from datetime import timedelta
from uuid import UUID

from sqlalchemy import func, select

from app.demo_data import PRODUCT_ID, STORE_ID
from app.models import Order


def order_body(quantity=1, product_id=PRODUCT_ID):
    return {
        "store_id": str(STORE_ID),
        "items": [{"product_id": str(product_id), "quantity": quantity}],
    }


async def create(client, actors, headers, quantity=1):
    response = await client.post(
        "/api/orders", json=order_body(quantity), headers=headers(actors["buyer"])
    )
    assert response.status_code == 201
    return response.json()["id"]


async def make_due(database, order_id):
    async with database.sessions() as db, db.begin():
        order = await db.get(Order, UUID(order_id))
        now = await db.scalar(select(func.clock_timestamp()))
        order.expires_at = now - timedelta(seconds=1)
