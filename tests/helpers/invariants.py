from sqlalchemy import func, select

from app.models import Order, OrderEvent, OrderItem, Stock


async def assert_balances(database):
    async with database.sessions() as db:
        held = {}
        for store_id, product_id, quantity in await db.execute(
            select(Order.store_id, OrderItem.product_id, func.sum(OrderItem.quantity))
            .join(OrderItem)
            .where(Order.status == "reserved")
            .group_by(Order.store_id, OrderItem.product_id)
        ):
            held[(store_id, product_id)] = quantity
        for stock in await db.scalars(select(Stock)):
            assert 0 <= stock.reserved <= stock.on_hand
            assert stock.reserved == held.get((stock.store_id, stock.product_id), 0)
        duplicates = await db.execute(
            select(OrderEvent.order_id)
            .where(OrderEvent.status != "reserved")
            .group_by(OrderEvent.order_id)
            .having(func.count() > 1)
        )
        assert duplicates.first() is None
