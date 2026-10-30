import asyncio
import logging
import socket
from uuid import UUID

import httpx
import pytest

from app.auth import create_token
from app.config import Settings
from app.main import create_app
from app.worker import run


@pytest.mark.parametrize(
    "path", ["/health", "/ready", "/api/auth/token", "/api/auth/me"]
)
async def test_connection_failure_is_a_controlled_response(path):
    # занимаем локальный порт без listen, чтобы получить настоящий отказ подключения
    with socket.socket() as closed_port:
        closed_port.bind(("127.0.0.1", 0))
        port = closed_port.getsockname()[1]
        settings = Settings(
            database_url=f"postgresql+asyncpg://unused:unused@127.0.0.1:{port}/stockroom_test",
            jwt_secret="public-test-key-for-database-outage-only",
            pool_timeout_seconds=0.2,
        )
        app = create_app(settings)
        headers = {
            "X-Request-ID": "database-outage",
            "Authorization": "Bearer " + create_token(UUID(int=1001), settings),
        }
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
                base_url="http://test",
            ) as client,
        ):
            if path.endswith("token"):
                response = await client.post(
                    path,
                    headers=headers,
                    json={"username": "buyer", "password": "demo-password"},
                )
            else:
                response = await client.get(path, headers=headers)
        assert response.status_code == (200 if path == "/health" else 503)
        assert response.headers["X-Request-ID"] == "database-outage"
        assert "unused" not in response.text
        if path.startswith("/api/"):
            assert response.json()["detail"]["code"] == "database_unavailable"
        elif path == "/ready":
            assert response.json() == {"status": "error", "database": "unavailable"}


async def test_worker_retries_a_real_connection_failure(monkeypatch, caplog):
    caplog.set_level(logging.ERROR, logger="app.worker")
    with socket.socket() as closed_port:
        closed_port.bind(("127.0.0.1", 0))
        port = closed_port.getsockname()[1]
        monkeypatch.setenv(
            "DATABASE_URL",
            f"postgresql+asyncpg://unused:unused@127.0.0.1:{port}/stockroom_test",
        )
        monkeypatch.setenv("POOL_TIMEOUT_SECONDS", "0.05")
        monkeypatch.setenv("EXPIRY_INTERVAL_SECONDS", "0.01")
        task = asyncio.create_task(run(once=False, limit=1))
        try:
            async with asyncio.timeout(3):
                while (
                    len(
                        [
                            record
                            for record in caplog.records
                            if record.name == "app.worker"
                            and record.message == "expiry scan failed"
                        ]
                    )
                    < 2
                ):
                    if task.done():
                        await task
                    await asyncio.sleep(0.01)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        assert "unused" not in caplog.text
