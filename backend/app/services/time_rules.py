"""Single Hong Kong calendar/instant policy for submitted and reviewed quotes."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

HK = ZoneInfo("Asia/Hong_Kong")


def hong_kong_today() -> date:
    return datetime.now(HK).date()


def validate_submission(*, as_of: date, quoted_at: datetime, now: datetime | None = None) -> None:
    if quoted_at.tzinfo is None:
        raise ValueError("snapshot_quote_timezone_required")
    today = hong_kong_today()
    if as_of > today:
        raise ValueError("snapshot_date_invalid")
    instant = now or datetime.now(timezone.utc)
    if quoted_at.astimezone(timezone.utc) > instant.astimezone(timezone.utc) + timedelta(minutes=5):
        raise ValueError("snapshot_quote_future")
    quote_day = quoted_at.astimezone(HK).date()
    if quote_day < as_of:
        raise ValueError("snapshot_quote_stale")
    if quote_day > as_of:
        raise ValueError("snapshot_date_invalid")
