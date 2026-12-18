"""add numeric-only model token usage observations"""

import sqlalchemy as sa
from alembic import op

revision = "20261213_0011"
down_revision = "20260821_0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "model_token_usage",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("model", sa.String(128), nullable=True),
        sa.Column("stage", sa.String(24), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_model_token_usage_occurred_at", "model_token_usage", ["occurred_at"])


def downgrade() -> None:
    op.drop_index("ix_model_token_usage_occurred_at", table_name="model_token_usage")
    op.drop_table("model_token_usage")
