from app.demo_data import OTHER_STORE_ID
from tests.test_expiry import make_due
from tests.test_orders import order_body


async def test_operations_only_count_the_staff_store(client, database, actors, headers):
    for store_id in (order_body()["store_id"], str(OTHER_STORE_ID)):
        response = await client.post(
            "/api/orders",
            json={**order_body(), "store_id": store_id},
            headers=headers(actors["buyer"]),
        )
        await make_due(database, response.json()["id"])
    response = await client.get(
        "/api/reports/operations", headers=headers(actors["staff"])
    )
    assert response.status_code == 200
    assert response.json()["reserved_orders"] == 1
    assert response.json()["overdue_orders"] == 1
    assert response.json()["oldest_overdue_seconds"] >= 1
    assert (
        await client.get("/api/reports/operations", headers=headers(actors["buyer"]))
    ).status_code == 403


async def test_request_id_is_validated_and_shared_with_domain_logs(
    client, actors, headers, caplog
):
    caplog.set_level("INFO")
    response = await client.post(
        "/api/orders",
        json=order_body(),
        headers={
            **headers(actors["buyer"]),
            "X-Request-ID": "checkout-test-01",
        },
    )
    assert response.headers["X-Request-ID"] == "checkout-test-01"
    assert any(
        "checkout-test-01" in record.message and "stock_lock_query_ms" in record.message
        for record in caplog.records
    )
    invalid = await client.get("/health", headers={"X-Request-ID": "bad value"})
    identifier = invalid.headers["X-Request-ID"]
    assert len(identifier) == 32
    assert identifier != "bad value"
