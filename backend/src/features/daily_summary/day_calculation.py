from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, Literal

from utils.stats_utils import (
    FULL_DAY_LEAVE_CODES,
    LunchSwipes,
    compute_day_stats,
    determine_missing_tap,
    extract_lunch_swipes,
    parse_shift_window,
)

if TYPE_CHECKING:
    from database import ShiftDefinition


@dataclass(frozen=True, slots=True)
class DailyCalculation:
    first_tap: datetime | None
    last_tap: datetime | None
    tap_count: int
    work_status: str
    note: str
    expected_hours: float
    workday_base: float
    is_night_shift: bool
    shift_category: str
    lunch: LunchSwipes | None
    hours_standard: float = 0.0
    hours_ot: float = 0.0
    minutes_late: int = 0
    minutes_early_leave: int = 0
    hours_p: float = 0.0
    hours_r: float = 0.0
    hours_o: float = 0.0
    hours_t: float = 0.0
    hours_c: float = 0.0
    hours_k: float = 0.0
    night_subsidy: float = 0.0


def calculate_day(
    *,
    work_date: date,
    shift_code: str,
    department: str | None,
    rules_pool: Sequence["ShiftDefinition"],
    has_assigned_shift: bool,
    first_tap: datetime | None,
    last_tap: datetime | None,
    tap_count: int,
    output: Literal["web", "excel"],
    lunch_logs: tuple[Sequence[datetime], Sequence[datetime]] | None = None,
    offboarded_without_taps: bool = False,
) -> DailyCalculation:
    """Calculate one Employee's day from grouped work taps and optional lunch Raw Logs.

    Lunch logs are supplied for the work date and the next calendar date.
    The output selects the existing web or Excel rules for incomplete days.
    """
    day_rules = rules_pool if has_assigned_shift else ()
    window = parse_shift_window(shift_code, department, rules_pool=day_rules)
    is_night_shift = bool(window["end_next_day"])
    code = shift_code.strip().upper()
    for_excel = output == "excel"
    shift_category = "NORMAL"
    if for_excel:
        category = next((rule.shift_category for rule in day_rules if rule.shift_code == code), None)
        shift_category = (category or "NORMAL").upper()

    lunch = None
    if lunch_logs is not None:
        work_date_logs, next_date_logs = lunch_logs
        taps = [*work_date_logs, *next_date_logs] if is_night_shift else work_date_logs
        if offboarded_without_taps:
            taps = ()
        elif not taps:
            taps = [tap for tap in (first_tap, last_tap) if tap is not None]
        lunch = extract_lunch_swipes(taps, work_date=work_date, is_night_shift=is_night_shift)

    if offboarded_without_taps:
        return DailyCalculation(
            first_tap=None,
            last_tap=None,
            tap_count=0,
            work_status="ABSENT",
            note="Không chấm công",
            expected_hours=0.0,
            workday_base=window["workday_base"],
            is_night_shift=is_night_shift,
            shift_category=shift_category,
            lunch=lunch,
        )

    full_day_leave = code in FULL_DAY_LEAVE_CODES
    if not tap_count or first_tap is None or last_tap is None or full_day_leave:
        has_taps = bool(tap_count) and first_tap is not None and last_tap is not None
        is_leave = full_day_leave if has_taps or for_excel else window["is_leave"]
        leave = window if is_leave or not for_excel else {}
        return DailyCalculation(
            first_tap=first_tap if has_taps else None,
            last_tap=last_tap if has_taps and (not for_excel or tap_count >= 2) else None,
            tap_count=tap_count if has_taps else 0,
            work_status="LEAVE" if is_leave else "ABSENT",
            note=code if is_leave else ("" if for_excel else "Vắng"),
            expected_hours=window["standard_hours"],
            workday_base=window["workday_base"],
            is_night_shift=is_night_shift,
            shift_category=shift_category,
            lunch=lunch,
            hours_p=leave.get("leave_hours_p", 0.0),
            hours_r=leave.get("leave_hours_r", 0.0),
            hours_o=leave.get("leave_hours_o", 0.0),
            hours_t=leave.get("leave_hours_t", 0.0),
            hours_c=leave.get("leave_hours_c", 0.0),
            hours_k=leave.get("leave_hours_k", 0.0),
        )

    (
        _, hours_standard, hours_ot, minutes_late, minutes_early_leave,
        hours_p, hours_r, hours_o, hours_t, hours_c, hours_k,
        night_subsidy, expected_hours, workday_base,
    ) = compute_day_stats(first_tap, last_tap, work_date, department, shift_code, rules_pool=day_rules)

    if for_excel:
        missing_tap = tap_count == 1 or (last_tap - first_tap).total_seconds() < 300
    else:
        boundary_hour = 20 if is_night_shift else 8
        before_shift = last_tap.date() == first_tap.date() and last_tap.hour < boundary_hour
        missing_tap = tap_count == 1 or first_tap == last_tap or before_shift

    work_status = "OK"
    note = ""
    if missing_tap:
        note = determine_missing_tap(first_tap, work_date, shift_code, department, day_rules)
        if note == "Missing Check-out":
            last_tap = None
            minutes_early_leave = 0
            work_status = "MISSING_WORK_OUT"
        elif note == "Missing Check-in":
            first_tap = None
            minutes_late = 0
            work_status = "MISSING_WORK_IN"
        if for_excel and any((hours_p, hours_r, hours_o, hours_t, hours_c, hours_k)):
            note = ""

    return DailyCalculation(
        first_tap=first_tap,
        last_tap=last_tap,
        tap_count=tap_count,
        work_status=work_status,
        note=note,
        expected_hours=expected_hours,
        workday_base=workday_base,
        is_night_shift=is_night_shift,
        shift_category=shift_category,
        lunch=lunch,
        hours_standard=hours_standard,
        hours_ot=hours_ot,
        minutes_late=minutes_late,
        minutes_early_leave=minutes_early_leave,
        hours_p=hours_p,
        hours_r=hours_r,
        hours_o=hours_o,
        hours_t=hours_t,
        hours_c=hours_c,
        hours_k=hours_k,
        night_subsidy=night_subsidy,
    )
