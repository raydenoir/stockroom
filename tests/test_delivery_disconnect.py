import asyncio
import json

from tests.conftest import TEST_URL
from tests.process_helpers import serve
from tests.test_delivery_http import CONTROL


async def test_disconnected_http_client_does_not_hold_quote_slots(
    database, actors, headers, unused_tcp_port_factory
):
    stub_port, api_port = unused_tcp_port_factory(), unused_tcp_port_factory()
    async with serve("delivery_stub.main:app", stub_port, TEST_URL) as stub:
        urls = {
            name: f"http://127.0.0.1:{stub_port}/providers/{name}/quote"
            for name in ("north", "south")
        }
        extra = {
            "DELIVERY_URLS": json.dumps(urls),
            "QUOTE_TIMEOUT_SECONDS": "5",
            "QUOTE_CONCURRENCY": "1",
        }
        await stub.post(
            "/control/north",
            json={"mode": "timeout", "delay_ms": 3000},
            headers=CONTROL,
        )
        async with serve("app.main:app", api_port, TEST_URL, extra) as api:
            _, writer = await asyncio.open_connection("127.0.0.1", api_port)
            try:
                token = headers(actors["buyer"])["Authorization"]
                writer.write(
                    (
                        "GET /api/delivery/quotes?postcode=420000 HTTP/1.1\r\n"
                        f"Host: 127.0.0.1:{api_port}\r\nAuthorization: {token}\r\n"
                        "Connection: close\r\n\r\n"
                    ).encode()
                )
                await writer.drain()
                async with asyncio.timeout(2):
                    while (await stub.get("/control/north", headers=CONTROL)).json()[
                        "active"
                    ] == 0:
                        await asyncio.sleep(0.02)
                writer.close()
                await writer.wait_closed()
                await stub.post("/control/north", json={"mode": "ok"}, headers=CONTROL)
                response = await asyncio.wait_for(
                    api.get(
                        "/api/delivery/quotes",
                        params={"postcode": "420000"},
                        headers=headers(actors["buyer"]),
                    ),
                    timeout=1,
                )
                assert response.status_code == 200
                assert all(quote["status"] == "ok" for quote in response.json())
            finally:
                writer.close()
                await writer.wait_closed()
