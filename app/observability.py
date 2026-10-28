import logging
import re
import time
from contextvars import ContextVar
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders

request_id = ContextVar("request_id", default="-")
logger = logging.getLogger(__name__)


class RequestLogMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        identifier = Headers(scope=scope).get("X-Request-ID", "")
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", identifier):
            identifier = uuid4().hex
        token = request_id.set(identifier)
        started = time.perf_counter()
        status = 500

        async def send_response(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = identifier
            await send(message)

        try:
            # передаём receive без обёрток, чтобы не терять отключение клиента
            await self.app(scope, receive, send_response)
        finally:
            path = scope.get("path", "").replace("\n", "\\n").replace("\r", "\\r")
            logger.info(
                "request_id=%s method=%s path=%s status=%s duration_ms=%.2f",
                identifier,
                scope["method"],
                path,
                status,
                (time.perf_counter() - started) * 1000,
            )
            request_id.reset(token)
