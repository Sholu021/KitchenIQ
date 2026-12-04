from datetime import date, datetime, timezone

from app.services.dashboard_service import (
    get_ist_date_bounds,
    get_ist_month_bounds,
)


def test_ist_day_bounds_align_to_midnight_in_india():
    start, end = get_ist_date_bounds(date(2026, 12, 3))

    assert start == datetime(2026, 12, 2, 18, 30, tzinfo=timezone.utc)
    assert end == datetime(2026, 12, 3, 18, 30, tzinfo=timezone.utc)
    assert start.tzinfo is not None
    assert end.tzinfo is not None


def test_ist_month_bounds_cover_exact_calendar_month():
    start, end = get_ist_month_bounds(date(2026, 12, 3))

    assert start == datetime(2026, 11, 30, 18, 30, tzinfo=timezone.utc)
    assert end == datetime(2026, 12, 31, 18, 30, tzinfo=timezone.utc)


def test_ist_month_bounds_handle_december_year_rollover():
    start, end = get_ist_month_bounds(date(2026, 12, 31))

    assert start == datetime(2026, 11, 30, 18, 30, tzinfo=timezone.utc)
    assert end == datetime(2026, 12, 31, 18, 30, tzinfo=timezone.utc)


def test_ist_month_bounds_handle_leap_february():
    start, end = get_ist_month_bounds(date(2028, 2, 15))

    assert start == datetime(2028, 1, 31, 18, 30, tzinfo=timezone.utc)
    assert end == datetime(2028, 2, 29, 18, 30, tzinfo=timezone.utc)
