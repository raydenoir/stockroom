from pydantic import AnyHttpUrl, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


class DatabaseSettings(BaseSettings):
    database_url: str = (
        "postgresql+asyncpg://stockroom:stockroom@127.0.0.1:25432/stockroom_demo"
    )
    pool_size: int = Field(default=10, ge=1, le=30)
    pool_overflow: int = Field(default=5, ge=0, le=10)
    pool_timeout_seconds: float = Field(default=5, gt=0, le=30)
    lock_timeout_ms: int = Field(default=5000, ge=1, le=60000)
    statement_timeout_ms: int = Field(default=10000, ge=1, le=120000)
    expiry_interval_seconds: float = Field(default=2, gt=0, le=60)

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    def database_name(self) -> str:
        return make_url(self.database_url).database or ""


class Settings(DatabaseSettings):
    jwt_secret: SecretStr = Field(min_length=32)
    token_hours: int = Field(default=8, ge=1, le=24)
    cookie_secure: bool = False
    reservation_seconds: int = Field(default=900, ge=1, le=86400)
    quote_timeout_seconds: float = Field(default=0.5, ge=0.05, le=10)
    quote_concurrency: int = Field(default=4, ge=1, le=32)
    delivery_urls: dict[str, AnyHttpUrl] = Field(
        default_factory=lambda: {
            "north": "http://127.0.0.1:18081/providers/north/quote",
            "south": "http://127.0.0.1:18081/providers/south/quote",
        },
        min_length=1,
        max_length=4,
    )
