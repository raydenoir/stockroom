import argparse
import asyncio
import json
import math
import os
import platform
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from app.config import Settings
from app.database import Database
from app.demo_data import STORE_ID
from app.models import Product, Stock
from app.seed import seed


async def demo(base_url: str) -> dict:
    settings = Settings()
    if settings.database_name() != "stockroom_demo":
        raise SystemExit("demo only creates data in stockroom_demo")
    if urlsplit(base_url).hostname not in {"127.0.0.1", "localhost", "api"}:
        raise SystemExit("demo requires a local API")
    database = Database(settings.database_url)
    product_id = uuid4()
    try:
        await seed(database)
        async with database.sessions() as db, db.begin():
            db.add(
                Product(
                    id=product_id,
                    sku=f"demo-{product_id.hex[:12]}",
                    name="Демо-товар для гонки",
                    price_minor=100000,
                )
            )
            await db.flush()
            db.add(
                Stock(store_id=STORE_ID, product_id=product_id, on_hand=5, reserved=0)
            )
        async with httpx.AsyncClient(
            base_url=base_url, timeout=15, trust_env=False
        ) as client:
            login_limit = asyncio.Semaphore(4)

            async def login(number):
                async with login_limit:
                    response = await client.post(
                        "/api/auth/token",
                        json={
                            "username": f"buyer-{number:02d}",
                            "password": "demo-password",
                        },
                    )
                    response.raise_for_status()
                    return response.json()["access_token"]

            tokens = await asyncio.gather(*(login(i) for i in range(1, 21)))
            body = {
                "store_id": str(STORE_ID),
                "items": [{"product_id": str(product_id), "quantity": 1}],
            }
            barrier = asyncio.Barrier(20)

            async def buy(number):
                async with httpx.AsyncClient(
                    base_url=base_url, timeout=15, trust_env=False
                ) as buyer:
                    await barrier.wait()
                    started = time.perf_counter()
                    response = await buyer.post(
                        "/api/orders",
                        json=body,
                        headers={
                            "Authorization": f"Bearer {tokens[number]}",
                            "Idempotency-Key": f"demo-{product_id}-{number}",
                        },
                    )
                    return number, response, (time.perf_counter() - started) * 1000

            results = await asyncio.gather(*(buy(i) for i in range(20)))
            successes = [(i, r) for i, r, _ in results if r.status_code == 201]
            rejections = [
                r
                for _, r, _ in results
                if r.status_code == 409 and r.json()["detail"]["code"] == "out_of_stock"
            ]
            if len(successes) != 5 or len(rejections) != 15:
                raise RuntimeError(
                    f"unexpected race result {[r.status_code for _, r, _ in results]}"
                )
            winner, order = successes[0]
            authorization = {"Authorization": f"Bearer {tokens[winner]}"}
            response = await client.post(
                f"/api/orders/{order.json()['id']}/cancel", headers=authorization
            )
            response.raise_for_status()
            retry_headers = {
                **authorization,
                "Idempotency-Key": f"replacement-{product_id}",
            }
            replacement = await client.post(
                "/api/orders", json=body, headers=retry_headers
            )
            replay = await client.post("/api/orders", json=body, headers=retry_headers)
            changed = {
                "store_id": str(STORE_ID),
                "items": [{"product_id": str(product_id), "quantity": 2}],
            }
            conflict = await client.post(
                "/api/orders", json=changed, headers=retry_headers
            )
            outsider = await client.get(
                replacement.headers["Location"],
                headers={"Authorization": f"Bearer {tokens[(winner + 1) % 20]}"},
            )
            if (
                replacement.status_code,
                replay.status_code,
                conflict.status_code,
                outsider.status_code,
            ) != (201, 200, 409, 404):
                raise RuntimeError("retry or ownership check failed")
            if replacement.json()["id"] != replay.json()["id"]:
                raise RuntimeError("replay created another order")
        async with database.sessions() as db:
            stock = await db.get(Stock, (STORE_ID, product_id))
            if (stock.on_hand, stock.reserved) != (5, 5):
                raise RuntimeError("stock balance is inconsistent")
        durations = sorted(duration for _, _, duration in results)
        return {
            "recorded_at": datetime.now(UTC).isoformat(),
            "scenario": "20 buyers, 5 units, cancellation and replacement",
            "requests": 20,
            "concurrency": 20,
            "created": 5,
            "out_of_stock": 15,
            "technical_errors": 0,
            "replacement_created": True,
            "replay_same_order": True,
            "changed_body_status": conflict.status_code,
            "foreign_order_status": outsider.status_code,
            "stock": {"on_hand": 5, "reserved": 5},
            "latency_ms": {
                "p50": round(statistics.median(durations), 2),
                "p95": round(durations[math.ceil(len(durations) * 0.95) - 1], 2),
            },
            "client": {
                "platform": platform.platform(),
                "python": platform.python_version(),
                "cpu_count": os.cpu_count(),
            },
            "product_id": str(product_id),
        }
    finally:
        await database.engine.dispose()


def main():
    parser = argparse.ArgumentParser(
        description="Гонка покупателей и проверка повторов"
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = asyncio.run(demo(args.base_url))
    body = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(body + "\n", encoding="utf-8")
    print(body)


if __name__ == "__main__":
    main()
