from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


class Settings(BaseSettings):
    database_url: str = (
        "postgresql+asyncpg://stockroom:stockroom@127.0.0.1:55432/stockroom_demo"
    )

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    def database_name(self) -> str:
        return make_url(self.database_url).database or ""
