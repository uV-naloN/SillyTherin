"""Add chats and chat_messages tables for durable chat history."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

CHAT_TITLE_MAX = 60


def upgrade() -> None:
    op.create_table(
        "chats",
        sa.Column("pk", sa.Integer(), nullable=False),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("project_pk", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("last_active_at", sa.Text(), nullable=False),
        sa.CheckConstraint(
            f"length(title) BETWEEN 1 AND {CHAT_TITLE_MAX}",
            name=op.f("ck_chats_title_length"),
        ),
        sa.ForeignKeyConstraint(
            ["project_pk"],
            ["projects.pk"],
            name=op.f("fk_chats_project_pk_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_chats")),
        sa.UniqueConstraint("slug", name=op.f("uq_chats_slug")),
    )
    op.create_index(
        "ix_chats_project_pk_last_active_at",
        "chats",
        ["project_pk", "last_active_at"],
        unique=False,
    )
    op.create_table(
        "chat_messages",
        sa.Column("pk", sa.Integer(), nullable=False),
        sa.Column("chat_pk", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("entry", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["chat_pk"],
            ["chats.pk"],
            name=op.f("fk_chat_messages_chat_pk_chats"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("pk", name=op.f("pk_chat_messages")),
        sa.UniqueConstraint(
            "chat_pk", "position", name=op.f("uq_chat_messages_chat_pk_position")
        ),
    )


def downgrade() -> None:
    saved_chats = op.get_bind().scalar(sa.text("SELECT count(*) FROM chats"))
    if saved_chats:
        raise RuntimeError(
            "Delete saved chats before downgrading; existing chats were not deleted."
        )
    op.drop_table("chat_messages")
    op.drop_index("ix_chats_project_pk_last_active_at", table_name="chats")
    op.drop_table("chats")
