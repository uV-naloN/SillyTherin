"""Add app_settings: app-wide choices such as the web search provider."""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "app_settings",
        sa.Column("pk", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "length(name) BETWEEN 1 AND 64", name=op.f("ck_app_settings_name_length")
        ),
        sa.CheckConstraint(
            "length(value) <= 256", name=op.f("ck_app_settings_value_length")
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_app_settings")),
        sa.UniqueConstraint("name", name=op.f("uq_app_settings_name")),
    )


def downgrade() -> None:
    op.drop_table("app_settings")
