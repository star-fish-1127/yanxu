"""Append-only independent review details.

Revision ID: 20261213_0003
Revises: 20261213_0002
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261213_0003"
down_revision = "20261213_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("review", "action", existing_type=sa.String(length=16), type_=sa.String(length=32), nullable=False)
    op.add_column("review", sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")))


def downgrade() -> None:
    op.drop_column("review", "details")
    op.alter_column("review", "action", existing_type=sa.String(length=32), type_=sa.String(length=16), nullable=False)
