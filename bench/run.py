"""Run paired k6 trials against disposable API and Postgres containers."""

import argparse
import json
import random
import subprocess
import time
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

PRODUCTS = """
INSERT INTO products(id,sku,name,price_minor)
 SELECT ('00000000-0000-0000-0000-'||lpad(i::text,12,'0'))::uuid,
 'bench-'||i,'Bench',100 FROM generate_series(2000,2031) AS i;
INSERT INTO stock(store_id, product_id,on_hand,reserved)
 SELECT '00000000-0000-0000-0000-000000000001',id,100000,0
 FROM products WHERE sku LIKE 'bench-%';
CREATE EXTENSION pg_stat_statements;
"""
RESET = """
TRUNCATE order_items,order_events,orders;
UPDATE stock SET reserved=0;
SELECT pg_stat_statements_reset();
"""
CHECK = """
WITH totals AS (
 SELECT store_id, product_id, sum(quantity) AS held
 FROM order_items i JOIN orders o ON i.order_id=o.id
 WHERE status='reserved' GROUP BY store_id,product_id
)
SELECT json_build_object(
 'orders',(SELECT count(*) FROM orders),
 'distinct_keys',(SELECT count(DISTINCT (user_id,idempotency_key)) FROM orders),
 'units',sum(reserved),
 'violations',count(*) FILTER(WHERE reserved<>coalesce(held,0)
 OR reserved<0 OR reserved>on_hand OR (on_hand<>100000 AND p.sku LIKE 'bench-%')),
 'lock_query_ms',(SELECT round(sum(total_exec_time)::numeric/nullif(sum(calls),0),3)
 FROM pg_stat_statements WHERE query ILIKE '%FOR UPDATE OF stock%'),
 'order_reads',(SELECT coalesce(sum(calls),0) FROM pg_stat_statements
 WHERE query ILIKE 'SELECT %' AND (query ILIKE '%FROM orders %'
 OR query ILIKE '%FROM order_items %' OR query ILIKE '%FROM order_events %'))
) FROM stock s JOIN products p ON s.product_id=p.id
LEFT JOIN totals t USING(store_id,product_id);
"""


def docker(*args, stdin=None, timeout=100):
    run = subprocess.run(
        ["docker", *args], input=stdin, text=True, capture_output=True, timeout=timeout
    )
    if run.returncode:
        raise RuntimeError(run.stderr[-1200:] or run.stdout[-1200:])
    return run.stdout.strip()


def launch(stack, network, name, image, *cmd, opts=()):
    cid = docker(
        "run", "-d", "--network", network, "--network-alias", name, *opts, image, *cmd
    )
    stack.callback(docker, "rm", "-f", "-v", cid)
    return cid


def experiment(args):
    with ExitStack() as stack:
        network = docker("network", "create", "--internal", "bench-" + uuid4().hex)
        stack.callback(docker, "network", "rm", network)
        pg = launch(
            stack,
            network,
            "pg",
            "postgres:17-alpine",
            "-c",
            "shared_preload_libraries=pg_stat_statements",
            opts=(
                "--tmpfs",
                "/var/lib/postgresql/data",
                "--cpus",
                "2",
                "-e",
                "POSTGRES_DB=stockroom_demo",
                "-e",
                "POSTGRES_PASSWORD=bench",
            ),
        )

        def sql(query):
            return docker(
                "exec",
                "-i",
                pg,
                "psql",
                "-XqAt",
                "-v",
                "ON_ERROR_STOP=1",
                "-U",
                "postgres",
                "-d",
                "stockroom_demo",
                stdin=query,
            )

        docker(
            "exec",
            pg,
            "sh",
            "-ec",
            "until pg_isready -h 127.0.0.1 -U postgres; do sleep 0.3; done",
        )
        env = (
            "-e",
            "DATABASE_URL=postgresql+asyncpg://postgres:bench@pg/stockroom_demo",
            "-e",
            "JWT_SECRET=" + uuid4().hex,
            "-e",
            "POOL_OVERFLOW=0",
        )
        docker(
            "run",
            "--rm",
            "--network",
            network,
            *env,
            args.before,
            "sh",
            "-ec",
            "alembic upgrade head && python -m app.seed",
        )
        sql(PRODUCTS)
        load = launch(
            stack,
            network,
            "load",
            "grafana/k6:1.4.2",
            "3600",
            opts=("--entrypoint", "sleep", "--cpus", "1"),
        )
        docker(
            "cp",
            str(Path(__file__).with_name("reserve.js").resolve()),
            load + ":/tmp/load.js",
        )
        versions = (
            {"before": args.before, "after": args.after}
            if args.after
            else {"before": args.before}
        )
        for label, image in versions.items():
            for n in (1, 2):
                launch(
                    stack,
                    network,
                    f"{label}-{n}",
                    image,
                    "uvicorn",
                    "app.main:app",
                    "--host",
                    "0.0.0.0",
                    "--workers",
                    str(n),
                    "--no-access-log",
                    opts=(*env, "--cpus", "2", "-e", f"POOL_SIZE={12 // n}"),
                )
        time.sleep(6)
        rng = random.Random(1512)
        for rep in range(args.repeats):
            cases = [(n, p) for n in (1, 2) for p in ("hot", "spread")]
            rng.shuffle(cases)
            for n, profile in cases:
                labels = list(versions)
                rng.shuffle(labels)
                for label in labels:
                    sql(RESET)
                    out = docker(
                        "exec",
                        load,
                        "k6",
                        "run",
                        "--quiet",
                        "--no-usage-report",
                        "-e",
                        f"API={label}-{n}",
                        "-e",
                        f"PROFILE={profile}",
                        "-e",
                        f"SECONDS={args.seconds}",
                        "-e",
                        f"RATE={args.rate}",
                        "/tmp/load.js",
                        timeout=args.seconds + 65,
                    )
                    r = json.loads(out)
                    db = json.loads(sql(CHECK))
                    if not (
                        db["orders"] == db["distinct_keys"] == db["units"] == r["total"]
                        and db["violations"] == 0
                        and r["created"] > 0
                    ):
                        raise RuntimeError((r, db))
                    print(
                        json.dumps(
                            dict(
                                rep=rep + 1,
                                label=label,
                                workers=n,
                                profile=profile,
                                seconds=args.seconds,
                                rate=args.rate,
                                **r,
                                **db,
                            )
                        ),
                        flush=True,
                    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("before")
    parser.add_argument("after", nargs="?")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--seconds", type=int, default=8)
    parser.add_argument("--rate", type=int, default=60)
    experiment(parser.parse_args())
