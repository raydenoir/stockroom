import logging
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from asyncpg import PostgresError
from fastapi import Depends, FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import router as auth_router
from app.catalog import router as catalog_router
from app.config import Settings
from app.database import Database, get_db
from app.errors import ServiceError
from app.observability import RequestLogMiddleware, request_id
from app.orders import router as orders_router
from app.quotes import QuoteService
from app.quotes import router as quotes_router
from app.reports import router as reports_router
from app.web import page
from app.web import router as web_router


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        database = Database(settings.database_url, options=settings)
        app.state.database = database
        app.state.settings = settings
        client = httpx.AsyncClient(
            timeout=5,
            trust_env=False,
            follow_redirects=False,
            limits=httpx.Limits(max_connections=settings.quote_concurrency),
        )
        app.state.quotes = QuoteService(
            client,
            {name: str(url) for name, url in settings.delivery_urls.items()},
            settings.quote_timeout_seconds,
            settings.quote_concurrency,
        )
        try:
            yield
        finally:
            await client.aclose()
            await database.engine.dispose()

    app = FastAPI(title="Stockroom", lifespan=lifespan)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    app.add_middleware(RequestLogMiddleware)
    app.include_router(catalog_router)
    app.include_router(auth_router)
    app.include_router(orders_router)
    app.include_router(quotes_router)
    app.include_router(reports_router)
    app.include_router(web_router)
    app.mount(
        "/static",
        StaticFiles(directory=Path(__file__).parent / "static"),
        name="static",
    )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        if request.url.path.startswith("/api/"):
            return JSONResponse(
                {
                    "detail": [
                        {key: item[key] for key in ("loc", "type", "msg")}
                        for item in error.errors()
                    ]
                },
                422,
            )
        if request.url.path == "/login":
            form = await request.form()
            return page(
                request,
                "login.html",
                {
                    "error": "Проверьте логин и длину пароля",
                    "username": str(form.get("username", ""))[:60],
                },
                422,
            )
        if request.url.path == "/delivery":
            return page(
                request,
                "delivery.html",
                {
                    "error": "Введите индекс из шести цифр",
                    "postcode": request.query_params.get("postcode", "")[:6],
                    "quotes": None,
                },
                422,
            )
        return page(
            request, "error.html", {"message": "Проверьте заполнение полей формы"}, 422
        )

    @app.exception_handler(ServiceError)
    async def service_error(request, error: ServiceError):
        if not request.url.path.startswith("/api/"):
            return page(
                request,
                "error.html",
                {"message": error.message, "incident_id": request_id.get()},
                error.status_code,
            )
        return JSONResponse(
            {"detail": {"code": error.code, "message": error.message}},
            error.status_code,
        )

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request, error):
        # не пишем SQL-параметры и строки подключения в ответ или журнал
        logging.getLogger(__name__).warning(
            "request_id=%s database_unavailable", request_id.get()
        )
        if request.url.path.startswith("/api/"):
            return JSONResponse(
                {
                    "detail": {
                        "code": "database_unavailable",
                        "message": (
                            "База временно недоступна, "
                            "повторите запрос с прежним ключом"
                        ),
                    }
                },
                503,
            )
        return page(
            request,
            "error.html",
            {
                "message": "База временно недоступна. Повторите действие позже.",
                "incident_id": request_id.get(),
            },
            503,
        )

    @app.get("/health", summary="Проверка API")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready", summary="Проверка подключения к БД")
    async def ready(db: AsyncSession = Depends(get_db)) -> JSONResponse:
        try:
            await db.execute(text("SELECT 1"))
        except (SQLAlchemyError, OSError, PostgresError):
            return JSONResponse({"status": "error", "database": "unavailable"}, 503)
        return JSONResponse({"status": "ok", "database": "ok"})

    return app


app = create_app()
