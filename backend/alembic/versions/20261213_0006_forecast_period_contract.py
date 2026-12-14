"""Forecast periods become real reporting periods; the workbook key is kept aside.

Revision ID: 20261213_0006
Revises: 20261213_0005
"""
import sqlalchemy as sa
from alembic import op

revision = "20261213_0006"
down_revision = "20261213_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("forecast", sa.Column("source_key", sa.String(length=48), nullable=True))
    op.add_column("forecast", sa.Column("period_status", sa.String(length=16), nullable=False, server_default="resolved"))
    # Old rows carry workbook keys such as bear27/bull in the period column. Mark them
    # so readers can tell a resolved period from a legacy placeholder.
    op.execute("UPDATE forecast SET source_key = period WHERE period ~* '^(bear|bull)'")
    op.execute("UPDATE forecast SET period_status = 'legacy' WHERE period ~* '^(bear|bull)'")
    op.alter_column("forecast", "period_status", server_default=None)


def downgrade() -> None:
    op.drop_column("forecast", "period_status")
    op.drop_column("forecast", "source_key")
