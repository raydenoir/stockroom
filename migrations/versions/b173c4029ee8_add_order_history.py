"""записываем переходы заказа"""

import sqlalchemy as sa
from alembic import op

revision = "b173c4029ee8"
down_revision = "a087fc316be4"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "order_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "status IN ('reserved', 'confirmed', 'cancelled', 'expired')",
            name="ck_order_event_status",
        ),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("order_id", "status", name="uq_order_event_status"),
    )
    op.execute(
        "INSERT INTO order_events (id, order_id, status, occurred_at, actor_id) "
        "SELECT gen_random_uuid(), id, status, created_at, user_id FROM orders"
    )


def downgrade():
    op.drop_table("order_events")
