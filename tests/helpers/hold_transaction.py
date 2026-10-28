import asyncio
import os

from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.database import Database
from app.demo_data import PRODUCT_ID, STORE_ID


async def main():
    url = os.environ["DATABASE_URL"]
    if make_url(url).database != "stockroom_test":
        raise SystemExit("this helper only runs against stockroom_test")
    database = Database(url)
    async with database.sessions() as db, db.begin():
        await db.execute(
            text(
                "UPDATE stock SET reserved = reserved + 1 "
                "WHERE store_id = :store_id AND product_id = :product_id"
            ),
            {"store_id": STORE_ID, "product_id": PRODUCT_ID},
        )
        print("locked", flush=True)
        await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
