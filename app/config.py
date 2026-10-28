from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


class Settings(BaseSettings):
    database_url: str = (
        "postgresql+asyncpg://stockroom:stockroom@127.0.0.1:25432/stockroom_demo"
    )
    jwt_secret: SecretStr = Field(min_length=32)
    token_hours: int = Field(default=8, ge=1, le=24)
    reservation_seconds: int = Field(default=900, ge=1, le=86400)
    expiry_interval_seconds: float = Field(default=2, gt=0, le=60)

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    def database_name(self) -> str:
        return make_url(self.database_url).database or ""
