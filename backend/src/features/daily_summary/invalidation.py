"""Mark scheduled days in the transaction that changes their input."""

from datetime import UTC, date, datetime, timedelta
from itertools import chain

from sqlalchemy import event, inspect, update
from sqlalchemy.orm import Session

from config import config
from database import (
    AttendanceLog, DailySummaryCoverage, EmployeeDailyShifts,
    EmployeeLocalRegistry, EmployeeMetadata, ShiftDefinition,
)


def track_source_changes():
    return config.DAILY_SUMMARY_MODE in {"track", "shadow", "on"}


def invalidate_days(session, days=None):
    if not track_source_changes():
        return
    connection = session.connection()
    table = DailySummaryCoverage.__table__
    statement = update(table).with_hint("WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql").values(
        source_revision=table.c.source_revision + 1, invalidated_at=datetime.now(UTC).replace(tzinfo=None),
    )
    if days is None:
        connection.execute(statement)
        return
    dates = sorted(days)
    for offset in range(0, len(dates), 500):
        connection.execute(statement.where(table.c.work_date.in_(dates[offset:offset + 500])))


def affected_days(obj, column, *, use_timestamp=False):
    state = inspect(obj)
    changes = state.attrs[column].history
    if state.persistent and changes.added and not changes.deleted:
        return None  # The previous date was expired, so mark the entire scheduled range.
    values = set(chain(changes.deleted, (getattr(obj, column),))) - {None}
    return {value.date() for value in values} if use_timestamp else values


def changes_employee_calculation(session, obj):
    from features.employees.registry_service import SOURCE_EXCEL_SYNCED

    fields = inspect(obj).attrs
    identity_changed = fields.employee_id.history.has_changes()
    created_or_deleted = obj in session.new or obj in session.deleted
    if fields.department.history.has_changes() or ((created_or_deleted or identity_changed) and obj.department is not None):
        return True
    if isinstance(obj, EmployeeLocalRegistry):
        membership = fields.source_status.history
        if created_or_deleted or identity_changed:
            return obj.source_status == SOURCE_EXCEL_SYNCED or SOURCE_EXCEL_SYNCED in membership.deleted
        if membership.has_changes():
            return (not membership.deleted or SOURCE_EXCEL_SYNCED in membership.deleted
                    or obj.source_status == SOURCE_EXCEL_SYNCED)
    return False


@event.listens_for(Session, "before_flush")
def invalidate_summary_after_source_changes(session, flush_context, instances):
    if not track_source_changes():
        return
    days = set()
    for obj in chain(session.new, session.deleted, session.dirty):
        if obj in session.dirty and not session.is_modified(obj, include_collections=False):
            continue
        if isinstance(obj, ShiftDefinition):
            invalidate_days(session)
            return
        if isinstance(obj, (EmployeeLocalRegistry, EmployeeMetadata)) and changes_employee_calculation(session, obj):
            invalidate_days(session)
            return
        if isinstance(obj, EmployeeDailyShifts):
            shift_days = affected_days(obj, "work_date")
            if shift_days is None:
                invalidate_days(session)
                return
            for day in shift_days:
                days.add(day)
                if day > date.min:
                    days.add(day - timedelta(days=1))
                if day < date.max:
                    days.add(day + timedelta(days=1))
        if not isinstance(obj, AttendanceLog):
            continue
        calendar_days = affected_days(obj, "attendance_date")
        timestamp_days = affected_days(obj, "attendance_time", use_timestamp=True)
        if calendar_days is None or timestamp_days is None:
            invalidate_days(session)
            return
        for day in calendar_days | timestamp_days:
            days.add(day)
            if day > date.min:
                days.add(day - timedelta(days=1))
    if days:
        invalidate_days(session, days)
