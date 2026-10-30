from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

OrderStatus = Literal["reserved", "confirmed", "cancelled", "expired"]
OrderTarget = Literal["confirmed", "cancelled"]


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    detail: ErrorDetail


class ValidationIssue(BaseModel):
    loc: list[str | int]
    type: str
    msg: str


class ValidationResponse(BaseModel):
    detail: list[ValidationIssue]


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


class OrderItemCreate(BaseModel):
    product_id: UUID
    quantity: int = Field(gt=0, le=1000, strict=True)

    model_config = ConfigDict(extra="forbid")


class OrderCreate(BaseModel):
    store_id: UUID
    items: list[OrderItemCreate] = Field(min_length=1, max_length=20)

    model_config = ConfigDict(extra="forbid")

    @field_validator("items")
    @classmethod
    def unique_products(cls, items):
        product_ids = [item.product_id for item in items]
        if len(product_ids) != len(set(product_ids)):
            raise ValueError("каждый товар указываем один раз")
        return items


class OrderItemRead(BaseModel):
    product_id: UUID
    product_name: str
    quantity: int
    price_minor: int

    model_config = ConfigDict(from_attributes=True)


class OrderEventRead(BaseModel):
    id: UUID
    status: str
    occurred_at: datetime
    actor_id: UUID | None

    model_config = ConfigDict(from_attributes=True)


class OrderSummary(BaseModel):
    id: UUID
    user_id: UUID
    store_id: UUID
    status: OrderStatus
    created_at: datetime
    expires_at: datetime
    total_minor: int
    items: list[OrderItemRead]

    model_config = ConfigDict(from_attributes=True)


class OrderRead(OrderSummary):
    history: list[OrderEventRead]


class OrderPage(BaseModel):
    items: list[OrderSummary]
    next_cursor: str | None


class DeliveryQuote(BaseModel):
    price_minor: int = Field(ge=0, le=100000000, strict=True)
    eta_days: int = Field(ge=0, le=30, strict=True)

    model_config = ConfigDict(extra="forbid")


class QuoteResult(BaseModel):
    provider: str
    status: Literal["ok", "timeout", "unavailable", "invalid_response"]
    price_minor: int | None = None
    eta_days: int | None = None


class SalesItem(BaseModel):
    product_id: UUID
    product_name: str
    quantity: int
    revenue_minor: int


class SalesReport(BaseModel):
    orders_count: int
    revenue_minor: int
    items: list[SalesItem]
