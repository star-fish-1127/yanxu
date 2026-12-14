"""Phase-two finance lineage plus phase-one retry-safe snapshot uniqueness.

Revision ID: 20261213_0005
Revises: 20261213_0004
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261213_0005"
down_revision = "20261213_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Rejected/cancelled history must not make a legitimate retry collide. Active
    # snapshots remain unique by normalized input and formula contract.
    op.drop_constraint("uq_valuation_snapshot_input", "valuation_snapshot", type_="unique")
    op.create_index("uq_valuation_snapshot_input_active", "valuation_snapshot", ["input_hash", "formula_version"], unique=True,
        postgresql_where=sa.text("state IN ('pending_review','effective')"))

    op.create_table(
        "metric_definition",
        sa.Column("metric_code", sa.String(length=80), nullable=False),
        sa.Column("definition_version", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("aliases", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("dimension", sa.String(length=32), nullable=False),
        sa.Column("canonical_unit", sa.String(length=40), nullable=False),
        sa.Column("multiplier", sa.Numeric(38, 18), nullable=False, server_default="1"),
        sa.Column("unit_multipliers", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("period_type", sa.String(length=32), nullable=False, server_default="duration"),
        sa.Column("basis", sa.String(length=120), nullable=False, server_default="disclosed"),
        sa.Column("applicable_models", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("explanation", sa.Text(), nullable=False, server_default=""),
        sa.Column("calculation_rule_version", sa.String(length=120), nullable=False),
        sa.PrimaryKeyConstraint("metric_code", "definition_version"),
    )
    metric_table = sa.table("metric_definition",
        sa.column("metric_code", sa.String), sa.column("definition_version", sa.Integer), sa.column("name", sa.String),
        sa.column("aliases", postgresql.JSONB), sa.column("dimension", sa.String), sa.column("canonical_unit", sa.String),
        sa.column("multiplier", sa.Numeric), sa.column("unit_multipliers", postgresql.JSONB),
        sa.column("period_type", sa.String), sa.column("basis", sa.String), sa.column("applicable_models", postgresql.JSONB),
        sa.column("explanation", sa.Text), sa.column("calculation_rule_version", sa.String))
    op.bulk_insert(metric_table, [
        {"metric_code": "revenue", "definition_version": 1, "name": "营业收入", "aliases": ["收入", "rev"], "dimension": "amount", "canonical_unit": "元", "multiplier": 1,
         "unit_multipliers": {"元": 1, "千元": 1000, "万元": 10000, "百万元": 1000000, "亿元": 100000000}, "period_type": "duration", "basis": "disclosed", "applicable_models": ["income", "growth", "cyclical"], "explanation": "按披露口径换算为元的营业收入。", "calculation_rule_version": "finance-v1"},
        {"metric_code": "net_profit", "definition_version": 1, "name": "净利润", "aliases": ["净利", "np"], "dimension": "amount", "canonical_unit": "元", "multiplier": 1,
         "unit_multipliers": {"元": 1, "千元": 1000, "万元": 10000, "百万元": 1000000, "亿元": 100000000}, "period_type": "duration", "basis": "disclosed", "applicable_models": ["income", "growth", "cyclical"], "explanation": "按披露口径换算为元的净利润。", "calculation_rule_version": "finance-v1"},
        {"metric_code": "dps", "definition_version": 1, "name": "每股股息", "aliases": ["每股派息"], "dimension": "per_share", "canonical_unit": "HKD/share", "multiplier": 1,
         "unit_multipliers": {"HKD/share": 1}, "period_type": "duration", "basis": "disclosed", "applicable_models": ["income"], "explanation": "每股宣派股息，不与总股息混用。", "calculation_rule_version": "finance-v1"},
    ])

    op.add_column("source", sa.Column("raw_excerpt", sa.Text(), nullable=True))
    op.add_column("fact", sa.Column("definition_version", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("fact", sa.Column("normalized_value", sa.Numeric(38, 18), nullable=True))
    op.add_column("fact", sa.Column("normalized_unit", sa.String(length=40), nullable=True))
    op.add_column("fact", sa.Column("verification_status", sa.String(length=32), nullable=False, server_default="pending"))
    op.add_column("fact", sa.Column("disclosed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("fact", sa.Column("supersedes_fact_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("fact", sa.Column("conversion_basis", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")))
    op.create_unique_constraint("uq_fact_id_security", "fact", ["id", "security_id"])
    # Legacy facts may predate a dictionary entry; only new API writes require one.
    op.create_foreign_key("fk_fact_supersedes", "fact", "fact", ["supersedes_fact_id"], ["id"])
    op.create_index("ix_fact_revision_disclosure", "fact", ["security_id", "metric", "period_end", "basis", "revision", "disclosed_at"])

    op.create_table(
        "research_fact",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fact_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("security_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("field_path", sa.Text(), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False, server_default="input"),
        sa.Column("conversion", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("converted_value", sa.Numeric(38, 18), nullable=True),
        sa.Column("converted_unit", sa.String(length=40), nullable=True),
        sa.Column("converted_currency", sa.String(length=8), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["version_id", "security_id"], ["research_version.id", "research_version.security_id"], name="fk_research_fact_version_security", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["fact_id", "security_id"], ["fact.id", "fact.security_id"], name="fk_research_fact_fact_security"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("version_id", "field_path", "fact_id", name="uq_research_fact_version_path_fact"),
    )
    op.create_index("ix_research_fact_fact", "research_fact", ["fact_id", "version_id"])

    op.add_column("actual_record", sa.Column("forecast_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("actual_record", sa.Column("fact_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("actual_record", sa.Column("scenario", sa.String(length=16), nullable=True))
    op.add_column("actual_record", sa.Column("difference", sa.Numeric(38, 18), nullable=True))
    op.add_column("actual_record", sa.Column("rate", sa.Numeric(38, 18), nullable=True))
    op.add_column("actual_record", sa.Column("comparison_status", sa.String(length=32), nullable=False, server_default="legacy_unmatched"))
    op.add_column("actual_record", sa.Column("comparison_reason", sa.Text(), nullable=True))
    op.create_foreign_key("fk_actual_forecast", "actual_record", "forecast", ["forecast_id"], ["id"])
    op.create_foreign_key("fk_actual_fact", "actual_record", "fact", ["fact_id"], ["id"])
    op.create_unique_constraint("uq_actual_forecast_fact", "actual_record", ["forecast_id", "fact_id"])

    op.create_table(
        "holding_cashflow",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("holding_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("scenario", sa.String(length=16), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("flow_date", sa.Date(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("amount", sa.Numeric(38, 18), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("ex_date", sa.Date(), nullable=True),
        sa.Column("payment_date", sa.Date(), nullable=True),
        sa.Column("fee_rate", sa.Numeric(38, 18), nullable=True),
        sa.Column("tax_rate", sa.Numeric(38, 18), nullable=True),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("rule_version", sa.String(length=120), nullable=False),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["holding_id"], ["holding.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("holding_id", "scenario", "sequence", name="uq_holding_cashflow_sequence"),
    )
    op.create_index("ix_holding_cashflow_scenario_date", "holding_cashflow", ["holding_id", "scenario", "flow_date"])

    op.create_table(
        "legacy_repair_run",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("security_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("period_label", sa.String(length=80), nullable=False),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column("verified_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("pending_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("conflict_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["security_id"], ["security.id"]),
        sa.ForeignKeyConstraint(["version_id"], ["research_version.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("security_id", "version_id", "period_label", "input_hash", name="uq_legacy_repair_input"),
    )


def downgrade() -> None:
    op.drop_table("legacy_repair_run")
    op.drop_index("ix_holding_cashflow_scenario_date", table_name="holding_cashflow")
    op.drop_table("holding_cashflow")
    op.drop_constraint("uq_actual_forecast_fact", "actual_record", type_="unique")
    op.drop_constraint("fk_actual_fact", "actual_record", type_="foreignkey")
    op.drop_constraint("fk_actual_forecast", "actual_record", type_="foreignkey")
    for name in ("comparison_reason", "comparison_status", "rate", "difference", "scenario", "fact_id", "forecast_id"):
        op.drop_column("actual_record", name)
    op.drop_index("ix_research_fact_fact", table_name="research_fact")
    op.drop_table("research_fact")
    op.drop_index("ix_fact_revision_disclosure", table_name="fact")
    op.drop_constraint("fk_fact_supersedes", "fact", type_="foreignkey")
    # No dictionary FK was imposed on legacy facts.
    op.drop_constraint("uq_fact_id_security", "fact", type_="unique")
    for name in ("conversion_basis", "supersedes_fact_id", "disclosed_at", "verification_status", "normalized_unit", "normalized_value", "definition_version"):
        op.drop_column("fact", name)
    op.drop_column("source", "raw_excerpt")
    op.drop_table("metric_definition")
    op.drop_index("uq_valuation_snapshot_input_active", table_name="valuation_snapshot")
    op.create_unique_constraint("uq_valuation_snapshot_input", "valuation_snapshot", ["input_hash"])
