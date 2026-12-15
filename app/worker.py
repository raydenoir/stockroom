import argparse
import asyncio
import logging

from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.orm import selectinload

from app.config import DatabaseSettings
from app.database import Database
from app.errors import DatabaseUnavailable
from app.models import Order
from app.order_transitions import finish_locked_order

logger = logging.getLogger(__name__)


async def expire_reservations(database: Database, limit: int = 100) -> int:
    expired = 0
    blocked = []
    for _ in range(limit):
        candidate_id = None
        try:
            # завершаем каждый заказ отдельно, долгий Stock пропускаем до нового прохода
            async with database.sessions() as db, db.begin():
                await db.execute(text("SET LOCAL lock_timeout = '200ms'"))
                order = await db.scalar(
                    select(Order)
                    .where(
                        Order.status == "reserved",
                        Order.expires_at <= func.statement_timestamp(),
                        Order.id.not_in(blocked),
                    )
                    .order_by(Order.expires_at, Order.id)
                    .limit(1)
                    .with_for_update(skip_locked=True, of=Order)
                    .options(selectinload(Order.items))
                )
                if order is None:
                    break
                candidate_id = order.id
                await finish_locked_order(db, order, "expired", None)
        except DBAPIError as error:
            if candidate_id is None or getattr(error.orig, "sqlstate", None) != "55P03":
                raise
            blocked.append(candidate_id)
            logger.info("expiry stock busy order_id=%s", candidate_id)
            continue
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
            except (SQLAlchemyError, DatabaseUnavailable):
                logger.error("expiry scan failed")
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
