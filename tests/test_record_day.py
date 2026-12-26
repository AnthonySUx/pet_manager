from datetime import date, datetime

import pytest

from pet_manager.api.record_day import record_day


@pytest.mark.parametrize(("stamp", "zone", "boundary", "expected"), [
    ("2026-12-25T18:59:59", "Asia/Tokyo", 4, "2026-12-25"),
    ("2026-12-25T19:00:00", "Asia/Tokyo", 4, "2026-12-26"),
    ("2026-03-08T07:59:59", "America/New_York", 4, "2026-03-07"),
    ("2026-03-08T08:00:00", "America/New_York", 4, "2026-03-08"),
    ("2026-11-01T08:59:59", "America/New_York", 4, "2026-10-31"),
    ("2026-11-01T09:00:00", "America/New_York", 4, "2026-11-01"),
    ("2026-03-08T06:59:59", "America/New_York", 2, "2026-03-07"),
    ("2026-03-08T07:00:00", "America/New_York", 2, "2026-03-08"),
    ("2026-12-31T14:59:59", "Asia/Tokyo", 0, "2026-12-31"),
    ("2026-12-31T15:00:00", "Asia/Tokyo", 0, "2027-01-01"),
    ("2027-01-01T22:59:59", None, 23, "2026-12-31"),
    ("2027-01-01T23:00:00", None, 23, "2027-01-01"),
    ("2026-12-26T03:59:59+09:00", "Asia/Tokyo", 4, "2026-12-25"),
    ("2026-12-25T14:00:00-05:00", "Asia/Tokyo", 4, "2026-12-26"),
    ("2027-01-01T03:00:00+02:00", None, 2, "2026-12-31"),
])
def test_record_day_uses_wall_clock_time(stamp, zone, boundary, expected):
    assert record_day(datetime.fromisoformat(stamp), zone, boundary) == date.fromisoformat(expected)
