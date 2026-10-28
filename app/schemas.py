from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class StoreRead(BaseModel):
    id: UUID
    name: str

    model_config = ConfigDict(from_attributes=True)


class ProductRead(BaseModel):
    id: UUID
    sku: str
    name: str
    price_minor: int = Field(ge=0)
    available: int = Field(ge=0)


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=60)
    password: SecretStr = Field(min_length=1, max_length=1024)


class TokenRead(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserRead(BaseModel):
    id: UUID
    username: str
    role: str
    store_id: UUID | None

    model_config = ConfigDict(from_attributes=True)
