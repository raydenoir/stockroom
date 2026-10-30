from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.models import Order
from tests.helpers.orders import order_body


async def test_sales_period_uses_issue_time_instead_of_creation_time(
    client, database, actors, headers
):
    response = await client.post(
        "/api/orders", json=order_body(), headers=headers(actors["buyer"])
    )
    order_id = UUID(response.json()["id"])
    async with database.sessions() as db, db.begin():
        order = await db.get(Order, order_id)
        order.created_at = datetime.now(UTC) - timedelta(days=30)
    assert (
        await client.post(
            f"/api/orders/{order_id}/confirm", headers=headers(actors["staff"])
        )
    ).status_code == 200
    now = datetime.now(UTC)
    report = await client.get(
        "/api/reports/sales",
        params={
            "since": (now - timedelta(days=1)).isoformat(),
            "until": (now + timedelta(days=1)).isoformat(),
        },
        headers=headers(actors["staff"]),
    )
    assert report.json()["orders_count"] == 1
    assert report.json()["revenue_minor"] == 350000
