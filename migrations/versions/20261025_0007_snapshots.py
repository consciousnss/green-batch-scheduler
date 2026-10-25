"""snapshots

Revision ID: 0007
Revises: 0006
Create Date: 2026-10-25 15:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "snapshots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("metric", sa.String(length=48), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("tox", sa.Float(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_snapshots")),
        sa.UniqueConstraint("ts", "metric", name=op.f("uq_snapshots_ts")),
        schema="eco",
    )
    op.create_index(op.f("ix_eco_snapshots_ts"), "snapshots", ["ts"], schema="eco")
    op.create_index(op.f("ix_eco_snapshots_metric"), "snapshots", ["metric"], schema="eco")


def downgrade() -> None:
    op.drop_index(op.f("ix_eco_snapshots_metric"), table_name="snapshots", schema="eco")
    op.drop_index(op.f("ix_eco_snapshots_ts"), table_name="snapshots", schema="eco")
    op.drop_table("snapshots", schema="eco")
