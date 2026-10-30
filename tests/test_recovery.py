import asyncio
from uuid import uuid4

import httpx
from sqlalchemy import select

from app.demo_data import PRODUCT_ID, STORE_ID
from app.main import create_app
from app.models import Product, Stock
from tests.conftest import TEST_URL
from tests.helpers.invariants import assert_balances
from tests.helpers.orders import order_body
from tests.process_helpers import serve


async def test_lost_response_after_commit_can_be_retried(
    application, database, actors, headers
):
    committed = asyncio.Event()

    async def discard_response(scope, receive, send):
        async def stop_after_commit(message):
            if message["type"] == "http.response.start":
                committed.set()
                await asyncio.Event().wait()
            await send(message)

        await application(scope, receive, stop_after_commit)

    auth = headers(actors["buyer"])
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=discard_response), base_url="http://test"
    ) as first:
        task = asyncio.create_task(
            first.post("/api/orders", json=order_body(), headers=auth)
        )
        try:
            await asyncio.wait_for(committed.wait(), 2)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application), base_url="http://test"
    ) as retry:
        response = await retry.post("/api/orders", json=order_body(), headers=auth)
    assert response.status_code == 200
    await assert_balances(database)


async def test_lock_timeout_is_technical_and_same_key_can_be_retried(
    database, actors, headers, settings
):
    app = create_app(settings.model_copy(update={"lock_timeout_ms": 50}))
    auth = {**headers(actors["buyer"]), "X-Request-ID": "blocked-reserve-test"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client,
    ):
        async with database.sessions() as blocker, blocker.begin():
            await blocker.scalar(
                select(Stock)
                .where(Stock.store_id == STORE_ID, Stock.product_id == PRODUCT_ID)
                .with_for_update()
            )
            response = await client.post("/api/orders", json=order_body(), headers=auth)
            assert response.status_code == 503
            assert response.json()["detail"]["code"] == "database_unavailable"
            assert response.headers["X-Request-ID"] == "blocked-reserve-test"
        assert (
            await client.post("/api/orders", json=order_body(), headers=auth)
        ).status_code == 201
    await assert_balances(database)


async def test_ten_races_across_two_independent_api_processes(
    database, actors, headers, unused_tcp_port_factory
):
    first_port, second_port = unused_tcp_port_factory(), unused_tcp_port_factory()
    async with (
        serve("app.main:app", first_port, TEST_URL) as first,
        serve("app.main:app", second_port, TEST_URL) as second,
    ):
        for _ in range(10):
            product_id = uuid4()
            async with database.sessions() as db, db.begin():
                db.add(
                    Product(
                        id=product_id,
                        sku=str(product_id),
                        name="Гонка двух API",
                        price_minor=10000,
                    )
                )
                await db.flush()
                db.add(
                    Stock(
                        store_id=STORE_ID, product_id=product_id, on_hand=5, reserved=0
                    )
                )
            barrier = asyncio.Barrier(20)

            async def buy(number, user):
                await barrier.wait()
                client = first if number % 2 else second
                return await client.post(
                    "/api/orders",
                    json=order_body(product_id=product_id),
                    headers=headers(user),
                )

            results = await asyncio.gather(
                *(buy(i, user) for i, user in enumerate(actors["race_buyers"]))
            )
            assert [r.status_code for r in results].count(201) == 5
            assert [r.status_code for r in results].count(409) == 15
            assert all(
                r.status_code == 201 or r.json()["detail"]["code"] == "out_of_stock"
                for r in results
            )
            await assert_balances(database)
