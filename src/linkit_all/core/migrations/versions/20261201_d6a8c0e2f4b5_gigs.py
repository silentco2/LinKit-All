"""jobs.kind (job | gig) and the gigs side table (Track D, CLAUDE.md §4, §5.6)

Revision ID: d6a8c0e2f4b5
Revises: c5f7b9d1e3a4
Create Date: 2026-12-01 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d6a8c0e2f4b5"
down_revision: str | None = "c5f7b9d1e3a4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("jobs") as batch:
        batch.add_column(sa.Column("kind", sa.String(32), nullable=False, server_default="job"))
        batch.create_index("ix_jobs_kind", ["kind"], unique=False)
    op.create_table(
        "gigs",
        sa.Column(
            "job_id", sa.Integer(), sa.ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("budget_min", sa.Float(), nullable=True),
        sa.Column("budget_max", sa.Float(), nullable=True),
        sa.Column("currency", sa.String(3), nullable=True),
        sa.Column("pay", sa.String(32), nullable=True),
        sa.Column("duration", sa.Text(), nullable=False, server_default=""),
        sa.Column("proposals", sa.Integer(), nullable=True),
        sa.Column("client_country", sa.String(64), nullable=True),
        sa.Column("client_rating", sa.Float(), nullable=True),
        sa.Column("client_spend", sa.Float(), nullable=True),
        sa.Column("skills", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("language", sa.String(8), nullable=True),
        sa.Column("difficulty", sa.String(32), nullable=True),
        sa.Column("est_hours", sa.Float(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("gigs")
    with op.batch_alter_table("jobs") as batch:
        batch.drop_index("ix_jobs_kind")
        batch.drop_column("kind")
