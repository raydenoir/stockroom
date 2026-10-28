import asyncio

import httpx
from fastapi import APIRouter, Depends, Query, Request

from app.auth import current_user
from app.errors import ServiceError
from app.schemas import DeliveryQuote, QuoteResult

router = APIRouter(prefix="/api/delivery", tags=["delivery"])


class QuoteService:
    def __init__(
        self,
        client: httpx.AsyncClient,
        urls: dict[str, str],
        timeout: float,
        concurrency: int,
    ):
        self.client = client
        self.urls = urls
        self.timeout = timeout
        self.semaphore = asyncio.Semaphore(concurrency)

    async def fetch(
        self, provider: str, url: str, postcode: str, deadline: float
    ) -> QuoteResult:
        try:
            # считаем в общий срок и ожидание свободного места, и сам запрос
            async with asyncio.timeout_at(deadline), self.semaphore:
                async with self.client.stream(
                    "GET",
                    url,
                    params={"postcode": postcode},
                    headers={"Accept-Encoding": "identity"},
                ) as response:
                    response.raise_for_status()
                    # не распаковываем неожиданные сжатые ответы в памяти
                    encoding = response.headers.get("Content-Encoding", "identity")
                    if encoding.lower() != "identity":
                        raise ValueError("provider must use identity encoding")
                    length = response.headers.get("Content-Length")
                    if length is not None and int(length) > 4096:
                        raise ValueError("provider response is too large")
                    body = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=1024):
                        if len(body) + len(chunk) > 4096:
                            raise ValueError("provider response is too large")
                        body.extend(chunk)
                    quote = DeliveryQuote.model_validate_json(body)
            return QuoteResult(provider=provider, status="ok", **quote.model_dump())
        except (TimeoutError, httpx.TimeoutException):
            return QuoteResult(provider=provider, status="timeout")
        except httpx.HTTPError:
            return QuoteResult(provider=provider, status="unavailable")
        except ValueError:
            return QuoteResult(provider=provider, status="invalid_response")

    async def get_quotes(self, postcode: str) -> list[QuoteResult]:
        deadline = asyncio.get_running_loop().time() + self.timeout
        tasks = [
            asyncio.create_task(self.fetch(provider, url, postcode, deadline))
            for provider, url in self.urls.items()
        ]
        try:
            return await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


async def wait_for_disconnect(request: Request):
    while True:
        message = await request.receive()
        if message["type"] == "http.disconnect":
            return


async def quotes_for_request(request: Request, postcode: str) -> list[QuoteResult]:
    quotes_task = asyncio.create_task(request.app.state.quotes.get_quotes(postcode))
    disconnect_task = asyncio.create_task(wait_for_disconnect(request))
    tasks = [quotes_task, disconnect_task]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if quotes_task in done:
            return await quotes_task
        raise ServiceError(499, "client_disconnected", "Запрос отменён")
    finally:
        # дожидаемся отмены дочерних запросов до освобождения обработчика
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@router.get(
    "/quotes",
    response_model=list[QuoteResult],
    summary="Предложения служб доставки",
    dependencies=[Depends(current_user)],
)
async def quotes(request: Request, postcode: str = Query(pattern=r"^[0-9]{6}$")):
    return await quotes_for_request(request, postcode)
