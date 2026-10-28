import asyncio

import httpx
import pytest

from app.quotes import QuoteService


class Chunks(httpx.AsyncByteStream):
    def __init__(self, chunks, wait=False):
        self.chunks = chunks
        self.read = 0
        self.closed = False
        self.started = asyncio.Event()
        self.wait = wait

    async def __aiter__(self):
        self.started.set()
        for chunk in self.chunks:
            self.read += 1
            yield chunk
        if self.wait:
            await asyncio.Event().wait()

    async def aclose(self):
        self.closed = True


@pytest.mark.parametrize("first_chunk", [1024, 8192])
async def test_oversize_stream_closes_without_reading_the_tail(first_chunk):
    stream = Chunks([b"x" * first_chunk] + [b"y" * 1024] * 1000)

    def handler(request):
        assert request.headers["Accept-Encoding"] == "identity"
        if request.url.path == "/fast":
            return httpx.Response(200, json={"price_minor": 12000, "eta_days": 2})
        return httpx.Response(200, stream=stream)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        service = QuoteService(
            client, {"slow": "http://stub/slow", "fast": "http://stub/fast"}, 1, 2
        )
        result = await service.get_quotes("420000")
    assert [r.status for r in result] == ["invalid_response", "ok"]
    assert stream.closed
    assert stream.read <= 5


async def test_compressed_response_is_rejected_before_decompression():
    stream = Chunks([b"compressed-content"] * 100)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200, headers={"Content-Encoding": "gzip"}, stream=stream
            )
        )
    ) as client:
        result = await QuoteService(client, {"one": "http://stub"}, 1, 1).get_quotes(
            "420000"
        )
    assert result[0].status == "invalid_response"
    assert stream.closed and stream.read == 0


@pytest.mark.parametrize("cancel", [True, False])
async def test_stream_is_closed_on_cancellation_or_deadline(cancel):
    stream = Chunks([b"{"], wait=True)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, stream=stream)
        )
    ) as client:
        service = QuoteService(client, {"one": "http://stub"}, 0.1, 1)
        task = asyncio.create_task(service.get_quotes("420000"))
        await asyncio.wait_for(stream.started.wait(), 1)
        if cancel:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            assert (await task)[0].status == "timeout"
        assert stream.closed
        assert not service.semaphore.locked()


async def test_deadline_expires_in_semaphore_queue_without_http_call():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"price_minor": 1, "eta_days": 1})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        service = QuoteService(client, {"one": "http://stub"}, 0.05, 1)
        await service.semaphore.acquire()
        try:
            result = await asyncio.wait_for(service.get_quotes("420000"), 1)
            assert result[0].status == "timeout"
            assert calls == 0
        finally:
            service.semaphore.release()
        assert (await service.get_quotes("420000"))[0].status == "ok"


@pytest.mark.parametrize(
    "body",
    [
        {"price_minor": 100000001, "eta_days": 1},
        {"price_minor": 1.5, "eta_days": 1},
        {"price_minor": 1, "eta_days": -1},
        {"price_minor": 1, "eta_days": 31},
        {"price_minor": 1, "eta_days": "2"},
        {"price_minor": 1},
        {"price_minor": 1, "eta_days": 1, "unexpected": "field"},
    ],
)
async def test_provider_dto_rejects_missing_extra_and_out_of_range_fields(body):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body))
    ) as client:
        result = await QuoteService(client, {"one": "http://stub"}, 1, 1).get_quotes(
            "420000"
        )
    assert result[0].status == "invalid_response"
