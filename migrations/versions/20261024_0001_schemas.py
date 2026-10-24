"""Схемы БД: auth, catalog, sim, eco, ops, audit

Revision ID: 0001
Revises:
Create Date: 2026-10-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMAS = ("auth", "catalog", "sim", "eco", "ops", "audit")


def upgrade() -> None:
    for name in SCHEMAS:
        op.execute(f"CREATE SCHEMA IF NOT EXISTS {name}")


def downgrade() -> None:
    for name in reversed(SCHEMAS):
        op.execute(f"DROP SCHEMA IF EXISTS {name} CASCADE")
