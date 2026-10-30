import os
import subprocess
import sys
from pathlib import Path
from uuid import UUID, uuid4

os.environ.setdefault("JWT_SECRET", "stockroom-test-signing-key-with-enough-length")

import httpx  # noqa: E402
import pytest  # noqa: E402
from pydantic_settings import BaseSettings, SettingsConfigDict  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from app.auth import create_token, password_hash  # noqa: E402
from app.config import Settings  # noqa: E402
from app.database import Database  # noqa: E402
from app.demo_data import (  # noqa: E402
    OTHER_STORE_ID,
    PRODUCT_ID,
    SECOND_PRODUCT_ID,
    STORE_ID,
)
from app.main import create_app  # noqa: E402
from app.models import Product, Stock, Store, User  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class DatabaseTestConfig(BaseSettings):
    test_database_url: str = (
        "postgresql+asyncpg://stockroom:stockroom@127.0.0.1:25433/stockroom_test"
    )
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


TEST_URL = DatabaseTestConfig().test_database_url
if make_url(TEST_URL).database != "stockroom_test":
    raise pytest.UsageError("TEST_DATABASE_URL must use the stockroom_test database")


@pytest.fixture(scope="session")
def migrated_database():
    environment = os.environ.copy()
    environment["DATABASE_URL"] = TEST_URL
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT,
        env=environment,
        check=True,
    )


@pytest.fixture
def settings():
    return Settings(database_url=TEST_URL)


@pytest.fixture
async def database(migrated_database):
    database = Database(TEST_URL)

    async def clear():
        async with database.engine.begin() as connection:
            await connection.execute(
                text("TRUNCATE users, stock, products, stores CASCADE")
            )

    await clear()
    try:
        yield database
    finally:
        await clear()
        await database.engine.dispose()


@pytest.fixture(scope="session")
def encoded_password():
    return password_hash.hash("demo-password")


@pytest.fixture
async def actors(database, encoded_password):
    users = {
        "buyer": User(
            id=UUID(int=1001),
            username="buyer",
            role="customer",
            store_id=None,
            password_hash=encoded_password,
        ),
        "other_buyer": User(
            id=UUID(int=1002),
            username="buyer-two",
            role="customer",
            store_id=None,
            password_hash=encoded_password,
        ),
        "staff": User(
            id=UUID(int=1003),
            username="staff",
            role="staff",
            store_id=STORE_ID,
            password_hash=encoded_password,
        ),
        "other_staff": User(
            id=UUID(int=1004),
            username="staff-north",
            role="staff",
            store_id=OTHER_STORE_ID,
            password_hash=encoded_password,
        ),
    }
    users["race_buyers"] = [
        User(
            id=UUID(int=1100 + i),
            username=f"buyer-{i:02d}",
            role="customer",
            store_id=None,
            password_hash=encoded_password,
        )
        for i in range(1, 21)
    ]
    async with database.sessions() as db, db.begin():
        db.add_all(
            [Store(id=STORE_ID, name="Центр"), Store(id=OTHER_STORE_ID, name="Север")]
        )
        db.add_all(
            [
                Product(
                    id=PRODUCT_ID, sku="keyboard", name="Клавиатура", price_minor=350000
                ),
                Product(
                    id=SECOND_PRODUCT_ID, sku="mouse", name="Мышь", price_minor=120000
                ),
            ]
        )
        await db.flush()
        for store_id in (STORE_ID, OTHER_STORE_ID):
            for product_id in (PRODUCT_ID, SECOND_PRODUCT_ID):
                db.add(
                    Stock(
                        store_id=store_id, product_id=product_id, on_hand=5, reserved=0
                    )
                )
        db.add_all(
            [users[name] for name in ("buyer", "other_buyer", "staff", "other_staff")]
        )
        db.add_all(users["race_buyers"])
    return users


@pytest.fixture
async def application(database, settings):
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
async def client(application):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application), base_url="http://test"
    ) as client:
        yield client


@pytest.fixture
def headers(settings):
    def for_user(user):
        return {
            "Authorization": "Bearer " + create_token(user.id, settings),
            "Idempotency-Key": str(uuid4()),
        }

    return for_user
