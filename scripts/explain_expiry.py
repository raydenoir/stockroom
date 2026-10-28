import argparse
import asyncio
import json
import statistics
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text

from app.config import DatabaseSettings
from app.database import Database


def query(cutoff):
    return (
        "SELECT id FROM bench_due WHERE status = 'reserved' "
        f"AND expires_at <= {cutoff} ORDER BY expires_at, id "
        "LIMIT 1 FOR UPDATE SKIP LOCKED"
    )


async def measure(connection, sql, params):
    ids = list((await connection.execute(text(sql), params)).scalars())
    await connection.execute(text(sql), params)
    plans = []
    for _ in range(5):
        result = await connection.scalar(
            text("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql), params
        )
        plans.append((json.loads(result) if isinstance(result, str) else result)[0])
    return {
        "ids": [str(value) for value in ids],
        "median_ms": statistics.median(p["Execution Time"] for p in plans),
        "plans": plans,
        "query": sql,
    }


async def benchmark():
    settings = DatabaseSettings()
    if settings.database_name() not in {"stockroom_demo", "stockroom_test"}:
        raise SystemExit("use only a local demo or test database")
    database = Database(settings.database_url)
    cases = []
    try:
        async with database.engine.begin() as connection:
            version = await connection.scalar(text("SELECT version()"))
            await connection.execute(
                text(
                    "CREATE TEMP TABLE bench_due (id uuid PRIMARY KEY, "
                    "status text NOT NULL, expires_at timestamptz NOT NULL) "
                    "ON COMMIT DROP"
                )
            )
            await connection.execute(
                text(
                    "CREATE INDEX bench_due_idx ON bench_due (expires_at, id) "
                    "WHERE status = 'reserved'"
                )
            )
            for overdue in (0, 500, 5000):
                await connection.execute(text("TRUNCATE bench_due"))
                cutoff = await connection.scalar(text("SELECT clock_timestamp()"))
                params = {"cutoff": cutoff, "overdue": overdue}
                await connection.execute(
                    text("""
                    INSERT INTO bench_due
                    SELECT md5(n::text)::uuid, 'reserved',
                           CASE WHEN n <= :overdue
                                THEN CAST(:cutoff AS timestamptz)
                                     - n * interval '1 second'
                                ELSE CAST(:cutoff AS timestamptz) + interval '1 day'
                                     + n * interval '1 second' END
                    FROM generate_series(1, 50000) AS n
                """),
                    params,
                )
                await connection.execute(text("ANALYZE bench_due"))
                old = await measure(connection, query("clock_timestamp()"), params)
                stable = await measure(
                    connection, query("statement_timestamp()"), params
                )
                fixed = await measure(connection, query(":cutoff"), params)
                if old["ids"] != stable["ids"] or old["ids"] != fixed["ids"]:
                    raise RuntimeError("candidate IDs differ")
                cases.append(
                    {
                        "rows": 50000,
                        "overdue": overdue,
                        "cutoff": cutoff.isoformat(),
                        "volatile": old,
                        "statement": stable,
                        "fixed": fixed,
                    }
                )
        return {
            "recorded_at": datetime.now(UTC).isoformat(),
            "postgresql": version,
            "runs_per_variant": 5,
            "dataset": "temporary table, no live rows changed",
            "cases": cases,
        }
    finally:
        await database.engine.dispose()


def main():
    parser = argparse.ArgumentParser(description="План выборки просроченных резервов")
    parser.add_argument(
        "--output", type=Path, default=Path(".artifacts/expiry-plan.json")
    )
    args = parser.parse_args()
    result = asyncio.run(benchmark())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            [
                {
                    "overdue": c["overdue"],
                    "volatile_ms": c["volatile"]["median_ms"],
                    "statement_ms": c["statement"]["median_ms"],
                }
                for c in result["cases"]
            ]
        )
    )


if __name__ == "__main__":
    main()
