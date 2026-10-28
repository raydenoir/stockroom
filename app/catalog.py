from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.errors import ServiceError
from app.models import Product, Stock, Store
from app.schemas import ProductRead, StoreRead

router = APIRouter(prefix="/api/stores", tags=["catalog"])


async def list_stores(db: AsyncSession) -> list[StoreRead]:
    stores = await db.scalars(select(Store).order_by(Store.name, Store.id))
    return [StoreRead.model_validate(store) for store in stores]


async def list_products(db: AsyncSession, store_id: UUID) -> list[ProductRead]:
    if await db.get(Store, store_id) is None:
        raise ServiceError(404, "store_not_found", "Магазин не найден")
    rows = await db.execute(
        select(
            Product.id,
            Product.sku,
            Product.name,
            Product.price_minor,
            (Stock.on_hand - Stock.reserved).label("available"),
        )
        .join(Stock, Stock.product_id == Product.id)
        .where(Stock.store_id == store_id)
        .order_by(Product.name, Product.id)
    )
    return [ProductRead.model_validate(row._mapping) for row in rows]


@router.get("", response_model=list[StoreRead], summary="Магазины")
async def get_stores(db: AsyncSession = Depends(get_db)):
    return await list_stores(db)


@router.get(
    "/{store_id}/products", response_model=list[ProductRead], summary="Товары и наличие"
)
async def get_products(store_id: UUID, db: AsyncSession = Depends(get_db)):
    return await list_products(db, store_id)
