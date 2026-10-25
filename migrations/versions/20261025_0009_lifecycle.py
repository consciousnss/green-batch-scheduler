"""lifecycle

Revision ID: 0009
Revises: 0008
Create Date: 2026-10-25 20:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "retention_rules",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("keep_days", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["auth.users.id"],
            name=op.f("fk_retention_rules_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_retention_rules")),
        sa.UniqueConstraint("category", name=op.f("uq_retention_rules_category")),
        schema="ops",
    )
    op.create_table(
        "deletion_requests",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dataset_id", sa.Integer(), nullable=True),
        sa.Column("dataset_name", sa.String(length=255), nullable=False),
        sa.Column("dataset_path", sa.String(length=1024), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("rule_id", sa.Integer(), nullable=True),
        sa.Column("requested_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_by", sa.Integer(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("executed_by", sa.Integer(), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["catalog.datasets.id"],
            name=op.f("fk_deletion_requests_dataset_id_datasets"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["rule_id"],
            ["ops.retention_rules.id"],
            name=op.f("fk_deletion_requests_rule_id_retention_rules"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"],
            ["auth.users.id"],
            name=op.f("fk_deletion_requests_requested_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"],
            ["auth.users.id"],
            name=op.f("fk_deletion_requests_decided_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["executed_by"],
            ["auth.users.id"],
            name=op.f("fk_deletion_requests_executed_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_deletion_requests")),
        schema="ops",
    )
    op.create_index(
        op.f("ix_ops_deletion_requests_dataset_id"),
        "deletion_requests",
        ["dataset_id"],
        schema="ops",
    )
    op.create_index(
        op.f("ix_ops_deletion_requests_status"), "deletion_requests", ["status"], schema="ops"
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_ops_deletion_requests_status"), table_name="deletion_requests", schema="ops"
    )
    op.drop_index(
        op.f("ix_ops_deletion_requests_dataset_id"), table_name="deletion_requests", schema="ops"
    )
    op.drop_table("deletion_requests", schema="ops")
    op.drop_table("retention_rules", schema="ops")
