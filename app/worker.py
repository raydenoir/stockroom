import argparse
import asyncio
import logging

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload

from app.config import DatabaseSettings
from app.database import Database
from app.models import Order
from app.order_service import finish_order

logger = logging.getLogger(__name__)


async def expire_reservations(database: Database, limit: int = 100) -> int:
    expired = 0
    for _ in range(limit):
        # завершаем каждый заказ отдельно и не держим блокировки целого пакета
        async with database.sessions() as db, db.begin():
            order = await db.scalar(
                select(Order)
                .where(
                    Order.status == "reserved",
                    Order.expires_at <= func.statement_timestamp(),
                )
                .order_by(Order.expires_at, Order.id)
                .limit(1)
                .with_for_update(skip_locked=True, of=Order)
                .options(selectinload(Order.items))
            )
            if order is None:
                break
            now = await db.scalar(select(func.clock_timestamp()))
            await finish_order(db, order, "expired", now, None)
        expired += 1
    return expired


async def run(once: bool, limit: int):
    settings = DatabaseSettings()
    database = Database(settings.database_url)
    try:
        if once:
            print(f"expired {await expire_reservations(database, limit)}", flush=True)
            return
        while True:
            try:
                count = await expire_reservations(database, limit)
                if count:
                    logger.info("expired orders count=%s", count)
            except SQLAlchemyError:
                logger.exception("expiry scan failed")
            await asyncio.sleep(settings.expiry_interval_seconds)
    finally:
        await database.engine.dispose()


def main():
    parser = argparse.ArgumentParser(description="Освобождение просроченных резервов")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args()
    if not 1 <= args.limit <= 1000:
        parser.error("limit must be between 1 and 1000")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    asyncio.run(run(args.once, args.limit))


if __name__ == "__main__":
    main()
