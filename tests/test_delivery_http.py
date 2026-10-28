import asyncio

import httpx
from sqlalchemy import func, select

from app.main import create_app
from app.models import Order
from app.quotes import QuoteService
from tests.conftest import TEST_URL
from tests.process_helpers import serve

CONTROL = {"X-Stub-Key": "local-stub-control"}


async def test_real_chunked_oversize_stops_early_and_keeps_fast_quote(
    database, unused_tcp_port
):
    async with serve("delivery_stub.main:app", unused_tcp_port, TEST_URL) as stub:
        await stub.post("/control/north", json={"mode": "oversize"}, headers=CONTROL)
        async with httpx.AsyncClient() as client:
            service = QuoteService(
                client,
                {
                    name: str(stub.base_url.join(f"/providers/{name}/quote"))
                    for name in ("north", "south")
                },
                1,
                2,
            )
            results = await service.get_quotes("420000")
            assert [r.status for r in results] == ["invalid_response", "ok"]
            async with asyncio.timeout(1):
                while True:
                    state = (await stub.get("/control/north", headers=CONTROL)).json()
                    if not state["active"]:
                        break
                    await asyncio.sleep(0.01)
            assert state["chunks_sent"] < 100
            await stub.post("/control/north", json={"mode": "ok"}, headers=CONTROL)
            assert all(r.status == "ok" for r in await service.get_quotes("420000"))


async def test_real_http_keeps_the_fast_quote_and_rejects_invalid_body(
    database, actors, headers, settings, unused_tcp_port
):
    async with serve("delivery_stub.main:app", unused_tcp_port, TEST_URL) as stub:
        urls = {
            name: str(stub.base_url.join(f"/providers/{name}/quote"))
            for name in ("north", "south")
        }
        app = create_app(
            settings.model_copy(
                update={"delivery_urls": urls, "quote_timeout_seconds": 0.15}
            )
        )
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                assert (
                    await stub.post(
                        "/control/south",
                        json={"mode": "timeout", "delay_ms": 1000},
                        headers=CONTROL,
                    )
                ).status_code == 200
                response = await asyncio.wait_for(
                    client.get(
                        "/api/delivery/quotes",
                        params={"postcode": "420000"},
                        headers=headers(actors["buyer"]),
                    ),
                    timeout=2,
                )
                assert [quote["status"] for quote in response.json()] == [
                    "ok",
                    "timeout",
                ]
                await stub.post(
                    "/control/north", json={"mode": "invalid"}, headers=CONTROL
                )
                await stub.post(
                    "/control/south", json={"mode": "error"}, headers=CONTROL
                )
                response = await client.get(
                    "/api/delivery/quotes",
                    params={"postcode": "420000"},
                    headers=headers(actors["buyer"]),
                )
                assert [quote["status"] for quote in response.json()] == [
                    "invalid_response",
                    "unavailable",
                ]
        async with database.sessions() as db:
            assert await db.scalar(select(func.count()).select_from(Order)) == 0


async def test_real_http_pool_is_reusable_after_cancellation(database, unused_tcp_port):
    async with serve("delivery_stub.main:app", unused_tcp_port, TEST_URL) as stub:
        await stub.post(
            "/control/north",
            json={"mode": "timeout", "delay_ms": 3000},
            headers=CONTROL,
        )
        urls = {"north": str(stub.base_url.join("/providers/north/quote"))}
        async with httpx.AsyncClient(
            limits=httpx.Limits(max_connections=1), trust_env=False
        ) as client:
            service = QuoteService(client, urls, 5, 1)
            task = asyncio.create_task(service.get_quotes("420000"))
            try:
                async with asyncio.timeout(2):
                    while (await stub.get("/control/north", headers=CONTROL)).json()[
                        "active"
                    ] == 0:
                        await asyncio.sleep(0.02)
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await stub.post("/control/north", json={"mode": "ok"}, headers=CONTROL)
                result = await asyncio.wait_for(service.get_quotes("420000"), timeout=1)
                assert result[0].status == "ok"
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


async def test_stub_control_requires_its_own_key(database, unused_tcp_port):
    async with serve("delivery_stub.main:app", unused_tcp_port, TEST_URL) as stub:
        response = await stub.post("/control/north", json={"mode": "error"})
        assert response.status_code == 403
