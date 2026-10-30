import asyncio
import os
import sys
from uuid import UUID

from sqlalchemy import event
from sqlalchemy.engine import make_url

from app.database import Database
from app.demo_data import PRODUCT_ID, STORE_ID
from app.models import User
from app.order_service import reserve
from app.schemas import OrderCreate


async def main():
    url = os.environ["DATABASE_URL"]
    if make_url(url).database != "stockroom_test":
        raise SystemExit("this helper only runs against stockroom_test")
    database = Database(url)

    def pause_after_stock(connection, cursor, statement, parameters, context, many):
        if statement.upper().startswith("UPDATE STOCK "):
            print("locked", flush=True)
            # останавливаем настоящий reserve до commit, при закрытии stdin откатываем
            sys.stdin.read(1)
            raise RuntimeError("test parent closed the transaction gate")

    try:
        async with database.sessions() as db:
            user = await db.get(User, UUID(int=1001))
        event.listen(
            database.engine.sync_engine, "after_cursor_execute", pause_after_stock
        )
        async with database.sessions() as db:
            await reserve(
                db,
                user,
                OrderCreate(
                    store_id=STORE_ID, items=[{"product_id": PRODUCT_ID, "quantity": 1}]
                ),
                900,
                "interrupted-reservation",
            )
    finally:
        await database.engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
