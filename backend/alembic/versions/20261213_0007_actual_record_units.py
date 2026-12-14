"""B02: every actual/review record must declare its own unit and canonical reading.

Two write paths used to land in one unitless column: ``/finance/actuals/compare``
stored the canonical value in 元 while the compatibility archive ``/versions/{id}/actuals``
stored the caller's forecast unit (for example 亿元). The page rendered both under the
same "实际规范值" header, which is a hundred-million-fold error.

The new columns make the unit explicit; existing rows are classified instead of guessed:
a record that points at a verified fact is a standard comparison in canonical 元, while
any older compatibility archive keeps ``unit_status='pending_review'`` because the original
unit cannot be recovered from the row alone.
"""
import sqlalchemy as sa
from alembic import op

revision = "20261213_0007"
down_revision = "20261213_0006"
branch_labels = None
depends_on = None

COLUMNS = (
    ("value_unit", sa.String(length=40)),
    ("value_currency", sa.String(length=8)),
    ("metric_code", sa.String(length=80)),
    ("normalized_value", sa.Numeric(38, 18)),
    ("normalized_unit", sa.String(length=40)),
    ("normalized_currency", sa.String(length=8)),
    ("normalized_difference", sa.Numeric(38, 18)),
    ("entry_type", sa.String(length=24)),
    ("unit_status", sa.String(length=24)),
)


def upgrade() -> None:
    for name, column in COLUMNS:
        op.add_column("actual_record", sa.Column(name, column, nullable=True))
    op.execute("UPDATE actual_record SET entry_type = CASE WHEN fact_id IS NULL THEN 'legacy_archive' ELSE 'standard_fact' END")
    op.execute("UPDATE actual_record SET unit_status = CASE WHEN fact_id IS NULL THEN 'pending_review' ELSE 'verified' END")
    # A canonical comparison always stores 元 / CNY in ``value``.
    op.execute("UPDATE actual_record SET value_unit = '元', value_currency = 'CNY', metric_code = metric,"
               " normalized_value = value, normalized_unit = '元', normalized_currency = 'CNY',"
               " normalized_difference = difference WHERE fact_id IS NOT NULL")
    op.alter_column("actual_record", "entry_type", nullable=False, existing_type=sa.String(length=24))
    op.alter_column("actual_record", "unit_status", nullable=False, existing_type=sa.String(length=24))
    # Compatibility archives recorded the caller's raw number; the unit is unknown unless
    # the forecast row still declares one, in which case we mirror it verbatim.
    op.execute("UPDATE actual_record SET value_unit = forecast.unit, value_currency = forecast.currency"
               " FROM forecast WHERE actual_record.forecast_id = forecast.id AND actual_record.fact_id IS NULL")


def downgrade() -> None:
    for name, _ in reversed(COLUMNS):
        op.drop_column("actual_record", name)
