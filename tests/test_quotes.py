import asyncio

import httpx
import pytest

from app.quotes import QuoteService

URLS = {"north": "http://provider/north", "south": "http://provider/south"}


async def test_slow_provider_does_not_discard_the_successful_quote():
    cancelled = asyncio.Event()

    async def handler(request):
        if request.url.path == "/north":
            return httpx.Response(200, json={"price_minor": 25000, "eta_days": 2})
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        service = QuoteService(client, URLS, timeout=0.05, concurrency=2)
        results = await asyncio.wait_for(service.get_quotes("420000"), 1)
    assert [result.status for result in results] == ["ok", "timeout"]
    assert results[0].price_minor == 25000
    assert cancelled.is_set()


@pytest.mark.parametrize(
    "response,status",
    [
        (httpx.Response(503), "unavailable"),
        (httpx.Response(200, content=b"not json"), "invalid_response"),
        (
            httpx.Response(200, json={"price_minor": -1, "eta_days": 2}),
            "invalid_response",
        ),
        (
            httpx.Response(200, json={"price_minor": True, "eta_days": 2}),
            "invalid_response",
        ),
        (httpx.Response(302, headers={"Location": "http://other/"}), "unavailable"),
    ],
)
async def test_provider_failures_are_explicit(response, status):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: response)
    ) as client:
        service = QuoteService(client, {"north": URLS["north"]}, 0.1, 1)
        result = (await service.get_quotes("420000"))[0]
    assert result.status == status
    assert result.price_minor is None


async def test_concurrency_limit_is_shared_between_requests():
    active = 0
    peak = 0
    two_started = asyncio.Event()
    release = asyncio.Event()

    async def handler(request):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        if active == 2:
            two_started.set()
        try:
            await release.wait()
            return httpx.Response(200, json={"price_minor": 10000, "eta_days": 1})
        finally:
            active -= 1

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        service = QuoteService(client, URLS, 2, 2)
        tasks = [asyncio.create_task(service.get_quotes("420000")) for _ in range(5)]
        try:
            await asyncio.wait_for(two_started.wait(), 1)
            assert active == peak == 2
        finally:
            release.set()
            results = await asyncio.gather(*tasks)
    assert peak == 2
    assert all(result.status == "ok" for group in results for result in group)


async def test_cancelling_parent_joins_children_and_releases_slots():
    started = asyncio.Event()
    active = 0
    quick = False

    async def handler(request):
        nonlocal active
        active += 1
        if active == 2:
            started.set()
        try:
            if not quick:
                await asyncio.Event().wait()
            return httpx.Response(200, json={"price_minor": 10000, "eta_days": 1})
        finally:
            active -= 1

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        service = QuoteService(client, URLS, 2, 2)
        task = asyncio.create_task(service.get_quotes("420000"))
        await asyncio.wait_for(started.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert active == 0
        quick = True
        assert all(
            result.status == "ok"
            for result in await asyncio.wait_for(service.get_quotes("420000"), 1)
        )
