"""добавляем покупателей и сотрудников"""

import sqlalchemy as sa
from alembic import op

revision = "5f904d87e921"
down_revision = "1b6d8fe103ac"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("username", sa.String(60), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("store_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "(role = 'customer' AND store_id IS NULL) OR "
            "(role = 'staff' AND store_id IS NOT NULL)",
            name="ck_user_role_store",
        ),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("username"),
    )


def downgrade():
    op.drop_table("users")
