"""ускоряем выборку просроченных резервов"""

import sqlalchemy as sa
from alembic import op

revision = "c1e7af29b650"
down_revision = "b173c4029ee8"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index(
        "ix_orders_due",
        "orders",
        ["expires_at", "id"],
        postgresql_where=sa.text("status = 'reserved'"),
    )


def downgrade():
    op.drop_index("ix_orders_due", table_name="orders")
