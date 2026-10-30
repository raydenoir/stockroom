from uuid import uuid4

from tests.helpers.orders import order_body


async def test_committed_key_conflicts_even_if_the_changed_store_is_unknown(
    client, actors, headers
):
    key = headers(actors["buyer"])
    first = await client.post("/api/orders", json=order_body(), headers=key)
    assert first.status_code == 201
    changed = {**order_body(), "store_id": str(uuid4())}
    response = await client.post("/api/orders", json=changed, headers=key)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "idempotency_conflict"


async def test_failed_reservation_does_not_consume_the_key(client, actors, headers):
    key = headers(actors["buyer"])
    failed = await client.post("/api/orders", json=order_body(6), headers=key)
    assert failed.status_code == 409
    retry = await client.post("/api/orders", json=order_body(), headers=key)
    assert retry.status_code == 201
