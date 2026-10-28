"""защищаем оформление заказа от повторов"""

import sqlalchemy as sa
from alembic import op

revision = "a087fc316be4"
down_revision = "7ae124f08c33"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("orders", sa.Column("idempotency_key", sa.String(128), nullable=True))
    op.add_column("orders", sa.Column("request_hash", sa.String(64), nullable=True))
    op.execute(
        "UPDATE orders SET idempotency_key = 'legacy-' || id::text, "
        "request_hash = repeat('0', 64)"
    )
    op.alter_column("orders", "idempotency_key", nullable=False)
    op.alter_column("orders", "request_hash", nullable=False)
    op.create_unique_constraint(
        "uq_order_user_key", "orders", ["user_id", "idempotency_key"]
    )


def downgrade():
    op.drop_constraint("uq_order_user_key", "orders", type_="unique")
    op.drop_column("orders", "request_hash")
    op.drop_column("orders", "idempotency_key")
