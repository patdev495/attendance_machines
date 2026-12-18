"""Rebuildable data for filtering the web Daily Summary in SQL."""

import logging
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import and_, delete, func, insert, literal, or_, select, true, update
from sqlalchemy.orm import Session

from database import DailySummaryCoverage as Coverage, DailySummaryFact as Fact
from database import EmployeeLocalRegistry, EmployeeMetadata, ShiftDefinition
from features.employees.registry_service import SOURCE_LOG_ONLY, matching_employee_ids
from features.employees.search import EmployeeSearchMode, employee_code_filter

from .report_query import build_daily_summary_query
from .service import process_summary_rows


# Bump whenever source grouping or the filter calculations change.
CALCULATION_VERSION = 1
logger = logging.getLogger(__name__)


def utc_now():
    return datetime.now(UTC).replace(tzinfo=None)


def dates_between(start: date, end: date):
    for offset in range((end - start).days + 1):
        yield start + timedelta(days=offset)


def schedule_days(engine, days, *, force=False):
    table = Coverage.__table__
    now = utc_now()
    with engine.begin() as connection:
        for day in days:
            exists = select(table.c.work_date).where(table.c.work_date == day).with_hint(
                table, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql",
            ).exists()
            values = select(literal(day), literal(0), literal(now)).where(~exists)
            connection.execute(insert(table).from_select(["work_date", "source_revision", "invalidated_at"], values))
            if force:
                connection.execute(update(table).where(table.c.work_date == day).values(
                    source_revision=table.c.source_revision + 1, invalidated_at=now,
                ))


def rebuild_day(engine, day: date) -> str:
    """Publish one day atomically if the source has not changed since it was read."""
    with Session(engine) as db:
        state = db.get(Coverage, day)
        if state is None:
            raise ValueError(f"Daily Summary day {day} has not been scheduled")
        revision = state.source_revision
        invalidated_at = state.invalidated_at
        if state.published_revision == revision and state.calculation_version == CALCULATION_VERSION:
            return "ready"
        source = build_daily_summary_query(db, day, day).query.all()
        calculated = process_summary_rows(source, db=db, include_lunch=False)
        facts = [
            dict(
                work_date=day, employee_id=row.employee_id, first_tap=row.first_tap,
                last_tap=row.last_tap, tap_count=row.tap_count, machine_ip=row.machine_ip,
                shift=row.shift, assigned_shift=row.assigned_shift, daily_shift_code=row.daily_shift_code,
                work_hours=item["work_hours"] or 0.0, minutes_late=item["minutes_late"],
                minutes_early_leave=item["minutes_early_leave"],
                matches_missing_filter=item["tap_count"] < 2 or bool(item["note"]),
            )
            for row, item in zip(source, calculated, strict=True)
        ]

    # The guarded update takes the write lock only during publication.
    with engine.begin() as connection:
        result = connection.execute(update(Coverage.__table__).where(
            Coverage.work_date == day, Coverage.source_revision == revision,
            or_(Coverage.calculation_version.is_(None), Coverage.calculation_version <= CALCULATION_VERSION),
        ).values(
            published_revision=revision, calculation_version=CALCULATION_VERSION,
            published_at=utc_now(),
        ))
        if result.rowcount != 1:
            return "changed"
        connection.execute(delete(Fact.__table__).where(Fact.work_date == day))
        if facts:
            connection.execute(insert(Fact.__table__), facts)
    logger.info("Daily Summary published day=%s rows=%s age_ms=%.1f", day, len(facts),
                (utc_now() - invalidated_at).total_seconds() * 1000)
    return "rebuilt"


def pending_days(engine, limit):
    with Session(engine) as db:
        return [day for (day,) in db.query(Coverage.work_date).filter(or_(
            Coverage.published_revision.is_(None),
            Coverage.published_revision != Coverage.source_revision,
            Coverage.calculation_version.is_(None),
            Coverage.calculation_version < CALCULATION_VERSION,
        )).order_by(Coverage.work_date.desc()).limit(limit)]


def ready_revisions(db, start, end):
    revisions = db.query(Coverage.work_date, Coverage.source_revision).filter(
        Coverage.work_date.between(start, end),
        Coverage.source_revision == Coverage.published_revision,
        Coverage.calculation_version == CALCULATION_VERSION,
    ).order_by(Coverage.work_date).all()
    return revisions if len(revisions) == (end - start).days + 1 else None


def load_stored_page(db, start, end, *, page, size, machine_ip, shift,
                     department, status, min_hours, max_hours, only_missing,
                     late_arrival, early_departure, employee_search="", search_mode=EmployeeSearchMode.CONTAINS):
    revisions = ready_revisions(db, start, end)
    if revisions is None:
        return None

    resolved_department = func.coalesce(EmployeeLocalRegistry.department, EmployeeMetadata.department)
    resolved_status = func.coalesce(EmployeeLocalRegistry.source_status, SOURCE_LOG_ONLY)
    query = db.query(
        Fact.employee_id, Fact.work_date, Fact.first_tap, Fact.last_tap, Fact.tap_count,
        Fact.shift, Fact.assigned_shift, Fact.daily_shift_code,
        func.coalesce(EmployeeLocalRegistry.emp_name, EmployeeMetadata.emp_name).label("emp_name"),
        func.coalesce(EmployeeLocalRegistry.full_emp_id, EmployeeMetadata.full_emp_id).label("full_emp_id"),
        resolved_department.label("department"), resolved_status.label("status"),
    ).outerjoin(EmployeeLocalRegistry, Fact.employee_id == EmployeeLocalRegistry.employee_id).outerjoin(
        EmployeeMetadata, Fact.employee_id == EmployeeMetadata.employee_id,
    ).filter(Fact.work_date.between(start, end))
    if employee_search:
        matches = matching_employee_ids(db, employee_search, search_mode)
        # Direct code matches produce rows only from Raw Logs and assigned daily shifts.
        has_logs_or_roster = or_(Fact.tap_count > 0, Fact.daily_shift_code.is_not(None))
        query = query.filter(or_(
            Fact.employee_id.in_(select(matches.c.employee_id)),
            and_(employee_code_filter(db, Fact.employee_id, employee_search, search_mode), has_logs_or_roster),
        ))
    if machine_ip:
        query = query.filter(Fact.machine_ip == machine_ip)
    if shift:
        query = query.filter(Fact.shift == shift)
    if department:
        query = query.filter(resolved_department == department)
    if status and status != "All":
        query = query.filter(resolved_status == status)
    if min_hours:
        query = query.filter(Fact.work_hours >= min_hours)
        if min_hours > 0:
            query = query.filter(Fact.tap_count > 0)
    if max_hours:
        query = query.filter(Fact.work_hours <= max_hours)
    if only_missing:
        query = query.filter(Fact.matches_missing_filter == true())
    if late_arrival:
        query = query.filter(Fact.minutes_late > 0)
    if early_departure:
        query = query.filter(Fact.minutes_early_leave > 0)

    offset = (page - 1) * size
    rows = query.add_columns(func.count().over().label("total_count")).order_by(
        Fact.work_date.desc(), Fact.employee_id,
    ).offset(offset).limit(size).all()
    total = rows[0].total_count if rows else (query.with_entities(func.count()).scalar() if offset else 0)
    if not rows and total > offset:
        return None  # Membership changed between the page and count queries.
    items = process_summary_rows(rows, db=db) if rows else []
    if ready_revisions(db, start, end) != revisions:
        return None
    return items, total
