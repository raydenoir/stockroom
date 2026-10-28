import argparse
import asyncio
import json
import os
import platform
import statistics
from datetime import UTC, datetime
from hashlib import md5
from pathlib import Path
from uuid import UUID

from sqlalchemy import text

from app.config import DatabaseSettings
from app.database import Database

QUERY = """
SELECT * FROM bench_orders
WHERE store_id = :store_id AND status = 'confirmed'
ORDER BY created_at DESC, id DESC
LIMIT 20
"""


async def measure(connection, parameters, runs):
    await connection.execute(text(QUERY), parameters)
    plans = []
    for _ in range(runs):
        result = await connection.scalar(
            text("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + QUERY), parameters
        )
        plans.append((json.loads(result) if isinstance(result, str) else result)[0])
    times = [plan["Execution Time"] for plan in plans]
    return {
        "execution_ms": times,
        "median_ms": statistics.median(times),
        "plan": plans[-1],
    }


async def benchmark(rows, runs):
    settings = DatabaseSettings()
    if settings.database_name() not in {"stockroom_demo", "stockroom_test"}:
        raise SystemExit("benchmark requires a local demo or test database")
    database = Database(settings.database_url)
    try:
        async with database.engine.begin() as connection:
            version = await connection.scalar(text("SELECT version()"))
            await connection.execute(
                text(
                    "CREATE TEMP TABLE bench_orders "
                    "(LIKE orders INCLUDING DEFAULTS INCLUDING CONSTRAINTS) "
                    "ON COMMIT DROP"
                )
            )
            await connection.execute(
                text("""
                INSERT INTO bench_orders
                    (id, user_id, store_id, status, created_at, expires_at,
                     total_minor, idempotency_key, request_hash)
                SELECT md5('order' || n::text)::uuid,
                       md5('user' || (n % 1000)::text)::uuid,
                       md5('store' || (n % 100)::text)::uuid,
                       CASE WHEN n % 3 = 0 THEN 'confirmed'
                            WHEN n % 3 = 1 THEN 'reserved' ELSE 'cancelled' END,
                       timestamptz '2026-10-01 00:00:00+00' + n * interval '1 second',
                       timestamptz '2026-10-01 00:15:00+00' + n * interval '1 second',
                       (n % 20 + 1) * 1000, 'bench-' || n::text, repeat('0', 64)
                FROM generate_series(1, :rows) AS n
            """),
                {"rows": rows},
            )
            await connection.execute(text("ANALYZE bench_orders"))
            parameters = {
                "store_id": UUID(md5(b"store42", usedforsecurity=False).hexdigest())
            }
            before = await measure(connection, parameters, runs)
            before_ids = list(
                (await connection.execute(text(QUERY), parameters)).scalars()
            )
            await connection.execute(
                text(
                    "CREATE INDEX bench_order_queue_idx ON bench_orders "
                    "(store_id, status, created_at, id)"
                )
            )
            await connection.execute(text("ANALYZE bench_orders"))
            after = await measure(connection, parameters, runs)
            after_ids = list(
                (await connection.execute(text(QUERY), parameters)).scalars()
            )
            if before_ids != after_ids or len(after_ids) != 20:
                raise RuntimeError("index changed query results")
            index_bytes = await connection.scalar(
                text("SELECT pg_relation_size('bench_order_queue_idx')")
            )
        return {
            "recorded_at": datetime.now(UTC).isoformat(),
            "rows": rows,
            "runs": runs,
            "stores": 100,
            "statuses": 3,
            "query": QUERY.strip(),
            "dataset": "temporary copy of orders, synthetic data, no live rows changed",
            "postgresql": version,
            "index_bytes": index_bytes,
            "client": {"platform": platform.platform(), "cpu_count": os.cpu_count()},
            "before": before,
            "after": after,
        }
    finally:
        await database.engine.dispose()


def main():
    parser = argparse.ArgumentParser(description="План запроса до и после индекса")
    parser.add_argument("--rows", type=int, default=100000)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--output", type=Path, default=Path(".artifacts/sql-plan.json"))
    args = parser.parse_args()
    if not 1000 <= args.rows <= 1000000 or not 1 <= args.runs <= 10:
        parser.error("rows must be 1000..1000000 and runs 1..10")
    result = asyncio.run(benchmark(args.rows, args.runs))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "before_ms": result["before"]["median_ms"],
                "after_ms": result["after"]["median_ms"],
                "index_bytes": result["index_bytes"],
            }
        )
    )


if __name__ == "__main__":
    main()
