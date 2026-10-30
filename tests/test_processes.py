import asyncio
import os
import sys

from sqlalchemy import func, select

from app.demo_data import PRODUCT_ID, STORE_ID
from app.models import Order, OrderEvent, Stock
from tests.conftest import ROOT, TEST_URL
from tests.helpers.orders import create, make_due, order_body
from tests.process_helpers import serve, stop_process


async def test_killed_transaction_rolls_back(client, database, actors, headers):
    environment = {**os.environ, "DATABASE_URL": TEST_URL}
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "tests.helpers.hold_transaction",
        cwd=ROOT,
        env=environment,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        stdin=asyncio.subprocess.PIPE,
    )
    try:
        line = await asyncio.wait_for(process.stdout.readline(), timeout=10)
        assert line.strip() == b"locked"
        assert process.returncode is None
        process.kill()
        await asyncio.wait_for(process.communicate(), timeout=5)
        async with database.sessions() as db:
            stock = await db.get(Stock, (STORE_ID, PRODUCT_ID))
            assert stock.reserved == 0
            assert await db.scalar(select(func.count()).select_from(Order)) == 0
        retry_headers = headers(actors["buyer"])
        retry_headers["Idempotency-Key"] = "interrupted-reservation"
        response = await client.post(
            "/api/orders", json=order_body(), headers=retry_headers
        )
        assert response.status_code == 201
        replay = await client.post(
            "/api/orders", json=order_body(), headers=retry_headers
        )
        assert replay.status_code == 200
        assert replay.json()["id"] == response.json()["id"]
    finally:
        await stop_process(process)


async def test_two_worker_processes_release_orders_once(
    client, database, actors, headers
):
    for _ in range(5):
        await make_due(database, await create(client, actors, headers))
    processes = []
    try:
        for _ in range(2):
            processes.append(
                await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "app.worker",
                    "--once",
                    cwd=ROOT,
                    env={**os.environ, "DATABASE_URL": TEST_URL},
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
            )
        outputs = await asyncio.wait_for(
            asyncio.gather(*(process.communicate() for process in processes)),
            timeout=15,
        )
        assert all(process.returncode == 0 for process in processes), outputs
        counts = [int(stdout.decode().strip().split()[-1]) for stdout, _ in outputs]
        assert sum(counts) == 5
        async with database.sessions() as db:
            stock = await db.get(Stock, (STORE_ID, PRODUCT_ID))
            assert stock.reserved == 0
            assert (
                await db.scalar(
                    select(func.count())
                    .select_from(OrderEvent)
                    .where(OrderEvent.status == "expired")
                )
                == 5
            )
    finally:
        for process in processes:
            await stop_process(process)


async def test_order_survives_api_process_restart(
    database, actors, headers, unused_tcp_port
):
    async with serve("app.main:app", unused_tcp_port, TEST_URL) as first:
        response = await first.post(
            "/api/orders", json=order_body(), headers=headers(actors["buyer"])
        )
        assert response.status_code == 201
        location = response.headers["Location"]
        original = response.json()
    async with serve("app.main:app", unused_tcp_port, TEST_URL) as second:
        response = await second.get(location, headers=headers(actors["buyer"]))
        assert response.status_code == 200
        assert response.json() == original
