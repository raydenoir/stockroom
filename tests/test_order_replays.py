import pytest
from sqlalchemy import func, select

from app.demo_data import PRODUCT_ID, STORE_ID
from app.models import Order, Stock
from app.worker import expire_reservations
from tests.helpers.orders import make_due, order_body


@pytest.mark.parametrize("terminal", ["confirmed", "cancelled", "expired"])
async def test_replay_after_a_terminal_state_does_not_reserve_again(
    client, database, actors, headers, terminal
):
    auth = headers(actors["buyer"])
    created = await client.post("/api/orders", json=order_body(), headers=auth)
    if terminal == "expired":
        await make_due(database, created.json()["id"])
        assert await expire_reservations(database) == 1
    else:
        actor = actors["staff"] if terminal == "confirmed" else actors["buyer"]
        action = "confirm" if terminal == "confirmed" else "cancel"
        assert (
            await client.post(
                created.headers["Location"] + "/" + action, headers=headers(actor)
            )
        ).status_code == 200
    replay = await client.post("/api/orders", json=order_body(), headers=auth)
    assert replay.status_code == 200
    assert replay.json()["id"] == created.json()["id"]
    assert replay.json()["status"] == terminal
    async with database.sessions() as db:
        stock = await db.get(Stock, (STORE_ID, PRODUCT_ID))
        assert (stock.on_hand, stock.reserved) == (
            4 if terminal == "confirmed" else 5,
            0,
        )
        assert await db.scalar(select(func.count()).select_from(Order)) == 1


async def test_openapi_describes_replay_errors_and_matches_saved_schema(application):
    import json

    from tests.conftest import ROOT

    schema = application.openapi()
    responses = schema["paths"]["/api/orders"]["post"]["responses"]
    assert {"200", "201", "401", "403", "404", "409", "422", "503"} <= responses.keys()
    assert responses["200"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "OrderRead"
    )
    assert responses["409"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "ErrorResponse"
    )
    assert "Location" in responses["200"]["headers"]
    assert schema == json.loads(
        (ROOT / "docs/openapi.json").read_text(encoding="utf-8")
    )
