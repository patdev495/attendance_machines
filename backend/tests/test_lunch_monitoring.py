import pytest
from datetime import datetime, date, time
from utils.stats_utils import extract_lunch_swipes

def test_extract_lunch_swipes_normal_4_taps():
    w_date = date(2026, 8, 5)
    taps = [
        datetime(2026, 8, 5, 7, 30),   # Check-in
        datetime(2026, 8, 5, 11, 25),  # Lunch Out
        datetime(2026, 8, 5, 12, 5),   # Lunch In
        datetime(2026, 8, 5, 16, 30),  # Check-out
    ]
    res = extract_lunch_swipes(taps)
    assert res["lunch_out"] == datetime(2026, 8, 5, 11, 25)
    assert res["lunch_in"] == datetime(2026, 8, 5, 12, 5)
    assert res["lunch_duration_minutes"] == 40
    assert res["lunch_late_minutes"] == 0
    assert res["lunch_status"] == "OK"

def test_extract_lunch_swipes_debounce_ignore_under_5_min():
    taps = [
        datetime(2026, 8, 5, 7, 30),
        datetime(2026, 8, 5, 11, 25, 0),   # Lunch Out
        datetime(2026, 8, 5, 11, 26, 30), # Duplicate tap < 5 min -> ignored for lunch_in
        datetime(2026, 8, 5, 12, 10, 0),  # Valid Lunch In >= 5 min
        datetime(2026, 8, 5, 16, 30),
    ]
    res = extract_lunch_swipes(taps)
    assert res["lunch_out"] == datetime(2026, 8, 5, 11, 25, 0)
    assert res["lunch_in"] == datetime(2026, 8, 5, 12, 10, 0)
    assert res["lunch_duration_minutes"] == 45
    assert res["lunch_status"] == "OK"

def test_extract_lunch_swipes_missing_lunch_in():
    taps = [
        datetime(2026, 8, 5, 7, 30),
        datetime(2026, 8, 5, 11, 30),  # Lunch Out
        datetime(2026, 8, 5, 16, 30),  # Evening Check-out
    ]
    res = extract_lunch_swipes(taps)
    assert res["lunch_out"] == datetime(2026, 8, 5, 11, 30)
    assert res["lunch_in"] is None
    assert res["lunch_duration_minutes"] is None
    assert res["lunch_late_minutes"] is None
    assert res["lunch_status"] == "MISSING_LUNCH_IN"

def test_extract_lunch_swipes_no_lunch_swipe():
    taps = [
        datetime(2026, 8, 5, 7, 30),
        datetime(2026, 8, 5, 16, 30),
    ]
    res = extract_lunch_swipes(taps)
    assert res["lunch_out"] is None
    assert res["lunch_in"] is None
    assert res["lunch_duration_minutes"] is None
    assert res["lunch_status"] == "NO_LUNCH_SWIPE"

def test_extract_lunch_swipes_window_bounds_1100_to_1301():
    taps_early = [
        datetime(2026, 8, 5, 7, 30),
        datetime(2026, 8, 5, 10, 59), # Too early (< 11:00)
        datetime(2026, 8, 5, 16, 30),
    ]
    res = extract_lunch_swipes(taps_early)
    assert res["lunch_status"] == "NO_LUNCH_SWIPE"

    taps_late = [
        datetime(2026, 8, 5, 7, 30),
        datetime(2026, 8, 5, 13, 1, 1), # Too late (> 13:01)
        datetime(2026, 8, 5, 16, 30),
    ]
    res = extract_lunch_swipes(taps_late)
    assert res["lunch_status"] == "NO_LUNCH_SWIPE"


def test_extract_lunch_swipes_accepts_exactly_five_minutes_apart():
    taps = [
        datetime(2026, 8, 5, 11, 0),
        datetime(2026, 8, 5, 11, 5),
    ]

    res = extract_lunch_swipes(taps)

    assert res["lunch_out"] == datetime(2026, 8, 5, 11, 0)
    assert res["lunch_in"] == datetime(2026, 8, 5, 11, 5)
    assert res["lunch_duration_minutes"] == 5
    assert res["lunch_status"] == "OK"


def test_extract_lunch_swipes_accepts_lunch_in_at_1300():
    taps = [
        datetime(2026, 8, 5, 12, 55),
        datetime(2026, 8, 5, 13, 0),
        datetime(2026, 8, 5, 16, 30),
    ]

    res = extract_lunch_swipes(taps)

    assert res["lunch_out"] == datetime(2026, 8, 5, 12, 55)
    assert res["lunch_in"] == datetime(2026, 8, 5, 13, 0)
    assert res["lunch_duration_minutes"] == 5
    assert res["lunch_status"] == "OK"


@pytest.mark.parametrize("work_date", [None, date(2026, 8, 5)])
def test_extract_lunch_swipes_accepts_lunch_in_at_1301(work_date):
    taps = [
        datetime(2026, 8, 5, 12, 55),
        datetime(2026, 8, 5, 13, 1),
    ]

    res = extract_lunch_swipes(taps, work_date=work_date)

    assert res["lunch_in"] == datetime(2026, 8, 5, 13, 1)
    assert res["lunch_duration_minutes"] == 6
    assert res["lunch_late_minutes"] == 0
    assert res["lunch_status"] == "OK"


@pytest.mark.parametrize(("return_time", "duration", "overage"), [
    (time(12, 29), 59, 0),
    (time(12, 30), 60, 0),
    (time(12, 30, 59), 60, 0),
    (time(12, 31), 61, 1),
])
def test_extract_lunch_swipes_counts_whole_minutes_over_60(return_time, duration, overage):
    work_date = date(2026, 8, 5)
    taps = [
        datetime(2026, 8, 5, 11, 30),
        datetime.combine(work_date, return_time),
    ]

    res = extract_lunch_swipes(taps, work_date=work_date)

    assert res["lunch_duration_minutes"] == duration
    assert res["lunch_late_minutes"] == overage


@pytest.mark.parametrize("work_date", [None, date(2026, 8, 5)])
def test_extract_lunch_swipes_requires_lunch_in_by_1301(work_date):
    taps = [
        datetime(2026, 8, 5, 11, 30),
        datetime(2026, 8, 5, 13, 1, 1),
        datetime(2026, 8, 5, 16, 30),
    ]

    res = extract_lunch_swipes(taps, work_date=work_date)

    assert res["lunch_out"] == datetime(2026, 8, 5, 11, 30)
    assert res["lunch_in"] is None
    assert res["lunch_duration_minutes"] is None
    assert res["lunch_late_minutes"] is None
    assert res["lunch_status"] == "MISSING_LUNCH_IN"


def test_extract_lunch_swipes_uses_cross_midnight_window_for_night_shift():
    w_date = date(2026, 8, 5)
    taps = [
        datetime(2026, 8, 5, 20, 0),
        datetime(2026, 8, 5, 23, 20),
        datetime(2026, 8, 6, 0, 10),
        datetime(2026, 8, 6, 5, 0),
    ]

    res = extract_lunch_swipes(taps, work_date=w_date, is_night_shift=True)

    assert res["lunch_out"] == datetime(2026, 8, 5, 23, 20)
    assert res["lunch_in"] == datetime(2026, 8, 6, 0, 10)
    assert res["lunch_duration_minutes"] == 50
    assert res["lunch_late_minutes"] == 0
    assert res["lunch_status"] == "OK"


def test_extract_lunch_swipes_counts_whole_minutes_over_60_across_midnight():
    w_date = date(2026, 8, 5)
    taps = [
        datetime(2026, 8, 5, 23, 20),
        datetime(2026, 8, 6, 1, 0, 59),
    ]

    res = extract_lunch_swipes(taps, work_date=w_date, is_night_shift=True)

    assert res["lunch_in"] == datetime(2026, 8, 6, 1, 0, 59)
    assert res["lunch_duration_minutes"] == 100
    assert res["lunch_late_minutes"] == 40
    assert res["lunch_status"] == "OK"


def test_extract_lunch_swipes_night_window_includes_2300_and_next_day_0100():
    w_date = date(2026, 8, 5)
    taps = [
        datetime(2026, 8, 5, 23, 0),
        datetime(2026, 8, 6, 1, 0),
    ]

    res = extract_lunch_swipes(taps, work_date=w_date, is_night_shift=True)

    assert res["lunch_out"] == datetime(2026, 8, 5, 23, 0)
    assert res["lunch_in"] == datetime(2026, 8, 6, 1, 0)
    assert res["lunch_status"] == "OK"


def test_extract_lunch_swipes_night_window_includes_next_day_0101():
    w_date = date(2026, 8, 5)
    taps = [
        datetime(2026, 8, 5, 23, 0),
        datetime(2026, 8, 6, 1, 1),
    ]

    res = extract_lunch_swipes(taps, work_date=w_date, is_night_shift=True)

    assert res["lunch_in"] == datetime(2026, 8, 6, 1, 1)
    assert res["lunch_late_minutes"] == 61
    assert res["lunch_status"] == "OK"


def test_extract_lunch_swipes_night_window_rejects_wrong_calendar_side():
    w_date = date(2026, 8, 5)
    taps = [
        datetime(2026, 8, 5, 0, 30),
        datetime(2026, 8, 5, 23, 30),
        datetime(2026, 8, 6, 1, 1, 1),
    ]

    res = extract_lunch_swipes(taps, work_date=w_date, is_night_shift=True)

    assert res["lunch_out"] == datetime(2026, 8, 5, 23, 30)
    assert res["lunch_in"] is None
    assert res["lunch_status"] == "MISSING_LUNCH_IN"
