from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from asyncpg import PostgresError
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import DatabaseSettings
from app.errors import DatabaseUnavailable


class Base(DeclarativeBase):
    pass


class Database:
    def __init__(self, url: str, *, options: DatabaseSettings | None = None):
        options = options or DatabaseSettings(database_url=url)
        self.engine = create_async_engine(
            url,
            pool_pre_ping=True,
            pool_size=options.pool_size,
            max_overflow=options.pool_overflow,
            pool_timeout=options.pool_timeout_seconds,
            connect_args={
                "timeout": options.pool_timeout_seconds,
                "server_settings": {
                    "lock_timeout": str(options.lock_timeout_ms),
                    "statement_timeout": str(options.statement_timeout_ms),
                },
            },
        )
        self._session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

    @asynccontextmanager
    async def sessions(self) -> AsyncIterator[AsyncSession]:
        try:
            async with self._session_factory() as session:
                yield session
        except (OSError, PostgresError) as error:
            # приводим и прямые ошибки подключения asyncpg к общему ответу API
            raise DatabaseUnavailable() from error


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.database.sessions() as db:
        yield db
