from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import router as auth_router
from app.catalog import router as catalog_router
from app.config import Settings
from app.database import Database, get_db
from app.errors import ServiceError
from app.orders import router as orders_router


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        database = Database(settings.database_url)
        app.state.database = database
        app.state.settings = settings
        try:
            yield
        finally:
            await database.engine.dispose()

    app = FastAPI(title="Stockroom", lifespan=lifespan)
    app.include_router(catalog_router)
    app.include_router(auth_router)
    app.include_router(orders_router)

    @app.exception_handler(ServiceError)
    async def service_error(request, error: ServiceError):
        return JSONResponse(
            {"detail": {"code": error.code, "message": error.message}},
            error.status_code,
        )

    @app.get("/health", summary="Проверка API")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready", summary="Проверка подключения к БД")
    async def ready(db: AsyncSession = Depends(get_db)) -> JSONResponse:
        try:
            await db.execute(text("SELECT 1"))
        except SQLAlchemyError:
            return JSONResponse({"status": "error", "database": "unavailable"}, 503)
        return JSONResponse({"status": "ok", "database": "ok"})

    return app


app = create_app()
