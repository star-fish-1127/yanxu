"""Normalize Decimal text in comparison basis.

Revision ID: 20261213_0002
Revises: 20261212_0001
"""
from decimal import Decimal, InvalidOperation

import sqlalchemy as sa
from alembic import op

revision = "20261213_0002"
down_revision = "20261212_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, comparison_basis FROM research_version WHERE comparison_basis LIKE '%target=%'")).all()
    for version_id, basis in rows:
        prefix, target = basis.rsplit("target=", 1)
        try:
            normalized = format(Decimal(target).normalize(), "f")
        except InvalidOperation:
            continue
        conn.execute(sa.text("UPDATE research_version SET comparison_basis = :basis, summary = jsonb_set(summary, '{comparison_basis}', to_jsonb(:basis::text), false) WHERE id = :id"), {"basis": f"{prefix}target={normalized}", "id": version_id})


def downgrade() -> None:
    # Canonicalization is lossless for numeric value; original display precision is not restored.
    pass
