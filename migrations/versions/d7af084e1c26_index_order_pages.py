"""индексируем страницы покупателя и очередь магазина"""

from alembic import op

revision = "d7af084e1c26"
down_revision = "c1e7af29b650"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_orders_user_created", "orders", ["user_id", "created_at", "id"])
    op.create_index(
        "ix_orders_store_status_created",
        "orders",
        ["store_id", "status", "created_at", "id"],
    )


def downgrade():
    op.drop_index("ix_orders_store_status_created", table_name="orders")
    op.drop_index("ix_orders_user_created", table_name="orders")
