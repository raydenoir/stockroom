import asyncio

from sqlalchemy.dialects.postgresql import insert

from app.config import Settings
from app.database import Database
from app.demo_data import OTHER_STORE_ID, PRODUCT_ID, SECOND_PRODUCT_ID, STORE_ID
from app.models import Product, Stock, Store


async def seed(database: Database):
    async with database.sessions() as db, db.begin():
        await db.execute(
            insert(Store)
            .values(
                [
                    {"id": STORE_ID, "name": "Центр"},
                    {"id": OTHER_STORE_ID, "name": "Север"},
                ]
            )
            .on_conflict_do_nothing()
        )
        await db.execute(
            insert(Product)
            .values(
                [
                    {
                        "id": PRODUCT_ID,
                        "sku": "keyboard",
                        "name": "Клавиатура",
                        "price_minor": 350000,
                    },
                    {
                        "id": SECOND_PRODUCT_ID,
                        "sku": "mouse",
                        "name": "Мышь",
                        "price_minor": 120000,
                    },
                ]
            )
            .on_conflict_do_nothing()
        )
        for store_id in (STORE_ID, OTHER_STORE_ID):
            for product_id in (PRODUCT_ID, SECOND_PRODUCT_ID):
                await db.execute(
                    insert(Stock)
                    .values(
                        store_id=store_id, product_id=product_id, on_hand=5, reserved=0
                    )
                    .on_conflict_do_nothing()
                )


async def main():
    settings = Settings()
    if settings.database_name() not in {"stockroom_demo", "stockroom_test"}:
        raise SystemExit("seed requires stockroom_demo or stockroom_test")
    database = Database(settings.database_url)
    try:
        await seed(database)
    finally:
        await database.engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
