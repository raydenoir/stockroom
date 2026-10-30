from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.demo_data import SECOND_PRODUCT_ID
from tests.helpers.orders import order_body


async def test_sales_share_one_snapshot_during_a_concurrent_issue(
    client, actors, headers, monkeypatch
):
    body = order_body()
    body["items"].append({"product_id": str(SECOND_PRODUCT_ID), "quantity": 2})
    created = await client.post(
        "/api/orders", json=body, headers=headers(actors["buyer"])
    )
    execute = AsyncSession.execute
    interleaved = False

    async def issue_after_first_read(db, statement, *args, **kwargs):
        nonlocal interleaved
        result = await execute(db, statement, *args, **kwargs)
        sql = str(statement).lower()
        if not interleaved and "sum(" in sql and "order_events" in sql:
            interleaved = True
            issued = await client.post(
                created.headers["Location"] + "/confirm",
                headers=headers(actors["staff"]),
            )
            assert issued.status_code == 200
        return result

    monkeypatch.setattr(AsyncSession, "execute", issue_after_first_read)
    now = datetime.now(UTC)
    response = await client.get(
        "/api/reports/sales",
        params={
            "since": (now - timedelta(days=1)).isoformat(),
            "until": (now + timedelta(days=1)).isoformat(),
        },
        headers=headers(actors["staff"]),
    )
    assert interleaved
    data = response.json()
    assert data["revenue_minor"] == sum(item["revenue_minor"] for item in data["items"])
    assert (data["orders_count"], data["revenue_minor"]) in {(0, 0), (1, 590000)}
    current = await client.get(response.request.url, headers=headers(actors["staff"]))
    assert current.json()["orders_count"] == 1
    assert current.json()["revenue_minor"] == 590000
    assert len(current.json()["items"]) == 2
