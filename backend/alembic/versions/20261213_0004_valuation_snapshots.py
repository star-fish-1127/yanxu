"""Phase-one append-only valuation snapshots; no historical backfill.

Revision ID: 20261213_0004
Revises: 20261213_0003
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261213_0004"
down_revision = "20261213_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("security", sa.Column("snapshot_read_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("security", sa.Column("snapshot_write_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_unique_constraint("uq_research_version_id_security", "research_version", ["id", "security_id"])
    op.create_unique_constraint("uq_quote_id_security", "quote", ["id", "security_id"])
    op.add_column("quote", sa.Column("request_hash", sa.String(length=64), nullable=True))
    op.add_column("quote", sa.Column("source_status", sa.String(length=32), nullable=False, server_default="linked"))
    op.create_unique_constraint("uq_quote_request_hash", "quote", ["request_hash"])
    op.create_table(
        "valuation_snapshot",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("security_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("quote_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("as_of", sa.Date(), nullable=False),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column("formula_version", sa.String(length=120), nullable=False),
        sa.Column("skill_hash", sa.String(length=64), nullable=False),
        sa.Column("summary", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("state", sa.String(length=32), nullable=False, server_default="pending_review"),
        sa.Column("invalid_reason", sa.Text(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["version_id"], ["research_version.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["security_id"], ["security.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["quote_id"], ["quote.id"]),
        sa.ForeignKeyConstraint(["job_id"], ["job.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["version_id", "security_id"], ["research_version.id", "research_version.security_id"], name="fk_snapshot_version_security"),
        sa.ForeignKeyConstraint(["quote_id", "security_id"], ["quote.id", "quote.security_id"], name="fk_snapshot_quote_security"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("input_hash", name="uq_valuation_snapshot_input"),
        sa.UniqueConstraint("job_id", name="uq_valuation_snapshot_job"),
    )
    op.create_index("ix_snapshot_security_state_asof", "valuation_snapshot", ["security_id", "state", "as_of"])
    op.create_index("ix_snapshot_version_asof", "valuation_snapshot", ["version_id", "as_of"])
    op.create_index("uq_snapshot_effective_version", "valuation_snapshot", ["version_id"], unique=True, postgresql_where=sa.text("state = 'effective' AND invalid_reason IS NULL"))
    op.create_index("uq_job_market_snapshot_active", "job", ["security_id"], unique=True, postgresql_where=sa.text("kind = 'market_snapshot' AND state IN ('queued','resolving','collecting','modeling','validating','pending_review')"))
    op.add_column("signal", sa.Column("snapshot_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_signal_snapshot", "signal", "valuation_snapshot", ["snapshot_id"], ["id"], ondelete="CASCADE")
    op.add_column("review", sa.Column("snapshot_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_review_snapshot", "review", "valuation_snapshot", ["snapshot_id"], ["id"], ondelete="CASCADE")


def downgrade() -> None:
    op.drop_constraint("fk_review_snapshot", "review", type_="foreignkey")
    op.drop_column("review", "snapshot_id")
    op.drop_constraint("fk_signal_snapshot", "signal", type_="foreignkey")
    op.drop_column("signal", "snapshot_id")
    op.drop_index("uq_job_market_snapshot_active", table_name="job")
    op.drop_index("uq_snapshot_effective_version", table_name="valuation_snapshot")
    op.drop_index("ix_snapshot_version_asof", table_name="valuation_snapshot")
    op.drop_index("ix_snapshot_security_state_asof", table_name="valuation_snapshot")
    op.drop_table("valuation_snapshot")
    op.drop_constraint("uq_quote_request_hash", "quote", type_="unique")
    op.drop_column("quote", "source_status")
    op.drop_column("quote", "request_hash")
    op.drop_constraint("uq_quote_id_security", "quote", type_="unique")
    op.drop_constraint("uq_research_version_id_security", "research_version", type_="unique")
    op.drop_column("security", "snapshot_write_enabled")
    op.drop_column("security", "snapshot_read_enabled")
