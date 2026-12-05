"""Add provider_keys: the keys saved in Settings → Providers."""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

KEY_MIN_CHARS = 8
KEY_MAX_CHARS = 512


def upgrade() -> None:
    op.create_table(
        "provider_keys",
        sa.Column("pk", sa.Integer(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("api_key", sa.Text(), nullable=True),
        sa.Column("saved_at", sa.Text(), nullable=True),
        sa.Column("env_imported_at", sa.Text(), nullable=True),
        sa.CheckConstraint(
            f"api_key IS NULL OR length(api_key) BETWEEN {KEY_MIN_CHARS} AND {KEY_MAX_CHARS}",
            name=op.f("ck_provider_keys_api_key_length"),
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_provider_keys")),
        sa.UniqueConstraint("provider", name=op.f("uq_provider_keys_provider")),
    )
    # The .env OpenRouter key is NOT read here: the app brings it in at startup, never a test database.


def downgrade() -> None:
    saved_keys = op.get_bind().scalar(
        sa.text("SELECT count(*) FROM provider_keys WHERE api_key IS NOT NULL")
    )
    if saved_keys:
        raise RuntimeError(
            "Remove your provider keys in Settings before downgrading; existing keys were not deleted."
        )
    op.drop_table("provider_keys")
