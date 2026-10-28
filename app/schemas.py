from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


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
