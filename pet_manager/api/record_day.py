"""Assign records to a household day using its local clock."""

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo


def record_day(occurred_at: datetime, timezone_name: str | None, day_start_hour: int) -> date:
    utc_time = (
        occurred_at.replace(tzinfo=timezone.utc)
        if occurred_at.utcoffset() is None
        else occurred_at.astimezone(timezone.utc)
    )
    zone = ZoneInfo(timezone_name) if timezone_name is not None else timezone.utc
    # Drop the offset before subtracting so DST does not change the clock boundary.
    clock_time = utc_time.astimezone(zone).replace(tzinfo=None)
    return (clock_time - timedelta(hours=day_start_hour)).date()
