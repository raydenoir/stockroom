import asyncio
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


async def stop_process(process):
    if process.returncode is None:
        process.terminate()
    try:
        return await asyncio.wait_for(process.communicate(), timeout=5)
    except TimeoutError:
        process.kill()
        return await process.communicate()


@asynccontextmanager
async def serve(module, port, database_url, extra_env=None):
    environment = os.environ.copy()
    environment["DATABASE_URL"] = database_url
    environment.update(extra_env or {})
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "uvicorn",
        module,
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--no-access-log",
        "--log-level",
        "warning",
        cwd=ROOT,
        env=environment,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", timeout=3
        ) as client:
            async with asyncio.timeout(15):
                while True:
                    if process.returncode is not None:
                        _, stderr = await process.communicate()
                        raise RuntimeError(stderr.decode(errors="replace"))
                    try:
                        response = await client.get("/health")
                        if response.status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    await asyncio.sleep(0.05)
            yield client
    finally:
        await stop_process(process)
