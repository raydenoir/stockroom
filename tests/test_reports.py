from datetime import UTC, datetime, timedelta

from app.demo_data import OTHER_STORE_ID, SECOND_PRODUCT_ID
from tests.helpers.orders import order_body


async def test_sales_only_include_issued_orders_of_own_store(client, actors, headers):
    cases = [
        (order_body(2), "staff", "confirm"),
        (order_body(1, SECOND_PRODUCT_ID), "staff", "confirm"),
        (order_body(), "buyer", "cancel"),
        ({**order_body(), "store_id": str(OTHER_STORE_ID)}, "other_staff", "confirm"),
    ]
    for body, actor, action in cases:
        response = await client.post(
            "/api/orders", json=body, headers=headers(actors["buyer"])
        )
        assert response.status_code == 201
        assert (
            await client.post(
                response.headers["Location"] + "/" + action,
                headers=headers(actors[actor]),
            )
        ).status_code == 200
    now = datetime.now(UTC)
    params = {
        "since": (now - timedelta(days=1)).isoformat(),
        "until": (now + timedelta(days=1)).isoformat(),
    }
    response = await client.get(
        "/api/reports/sales", params=params, headers=headers(actors["staff"])
    )
    assert response.status_code == 200
    assert response.json()["orders_count"] == 2
    assert response.json()["revenue_minor"] == 820000
    assert sum(item["quantity"] for item in response.json()["items"]) == 3
    north = await client.get(
        "/api/reports/sales", params=params, headers=headers(actors["other_staff"])
    )
    assert north.json()["revenue_minor"] == 350000
    assert (
        await client.get(
            "/api/reports/sales", params=params, headers=headers(actors["buyer"])
        )
    ).status_code == 403


async def test_sales_dates_require_a_valid_timezone_aware_period(
    client, actors, headers
):
    response = await client.get(
        "/api/reports/sales",
        params={"since": "2026-10-01T00:00:00", "until": "2026-11-01T00:00:00Z"},
        headers=headers(actors["staff"]),
    )
    assert response.status_code == 422
