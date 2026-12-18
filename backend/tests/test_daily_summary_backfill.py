import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep
from datetime import date, datetime, time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from database import AttendanceLog, Base, EmployeeDailyShifts, EmployeeLocalRegistry, ShiftDefinition, get_db


BACKFILL = Path(__file__).resolve().parents[1] / "scripts" / "backfill_daily_summary.py"
DAY = "2026-09-10"
RANGE = {"start_date": DAY, "end_date": DAY}


@pytest.fixture
def summary_database(client, tmp_path, monkeypatch):
    from config import config

    path = tmp_path / "summary.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    monkeypatch.setattr(type(config), "DAILY_SUMMARY_MODE", "on", raising=False)

    def session():
        with Session(engine) as db:
            yield db

    original = client.app.dependency_overrides[get_db]
    client.app.dependency_overrides[get_db] = session
    try:
        yield path, engine
    finally:
        client.app.dependency_overrides[get_db] = original
        engine.dispose()


def backfill(path, start=DAY, end=DAY):
    return subprocess.run(
        [sys.executable, str(BACKFILL), start, end, "--sqlite", str(path)],
        capture_output=True, text=True, timeout=20,
        env={**os.environ, "DEMO_MODE": "false", "DB_SERVER": "127.0.0.1,1"},
    )


def test_backfill_serves_filtered_daily_summary_with_stable_totals(client, summary_database):
    path, engine = summary_database
    with Session(engine) as db:
        db.add_all(EmployeeLocalRegistry(employee_id=employee, source_status="excel_synced")
                   for employee in ("E1", "E2", "E3"))
        for employee, hours in (("E1", (9, 17)), ("E2", (8, 17))):
            for hour in hours:
                tap = datetime.fromisoformat(DAY).replace(hour=hour)
                db.add(AttendanceLog(employee_id=employee, attendance_date=tap.date(),
                                     attendance_time=tap, machine_ip="192.0.2.1"))
        db.commit()

    for _ in range(2):
        result = backfill(path)
        assert result.returncode == 0, result.stdout + result.stderr

    response = client.get("/api/daily-summary", params={**RANGE, "late_arrival": True, "size": 1})
    assert response.status_code == 200
    assert response.headers["X-Daily-Summary-Source"] == "stored"
    assert response.json()["total_count"] == response.json()["total_pages"] == 1
    assert [(row["employee_id"], row["minutes_late"]) for row in response.json()["items"]] == [("E1", 60)]

    beyond = client.get("/api/daily-summary", params={**RANGE, "late_arrival": True, "size": 1, "page": 2})
    assert beyond.json() == {"items": [], "total_count": 1, "total_pages": 1, "page": 2, "size": 1}


def test_late_raw_log_reopens_previous_work_date_until_it_is_rebuilt(client, summary_database):
    path, engine = summary_database
    day = date.fromisoformat(DAY)
    with Session(engine) as db:
        db.add_all([
            EmployeeLocalRegistry(employee_id="NIGHT", source_status="excel_synced"),
            ShiftDefinition(shift_code="D", start_time=time(20), end_time=time(5), is_night_shift=True),
            EmployeeDailyShifts(employee_id="NIGHT", shift_code="D", work_date=day),
            AttendanceLog(employee_id="NIGHT", attendance_date=day, attendance_time=datetime(2026, 9, 10, 20),
                          machine_ip="192.0.2.1"),
        ])
        db.commit()

    result = backfill(path)
    assert result.returncode == 0, result.stdout + result.stderr
    before = client.get("/api/daily-summary", params={**RANGE, "only_missing": True})
    assert before.headers["X-Daily-Summary-Source"] == "stored"
    assert before.json()["total_count"] == 1

    with Session(engine) as db:
        db.add(AttendanceLog(employee_id="NIGHT", attendance_date=date(2026, 9, 11),
                             attendance_time=datetime(2026, 9, 11, 5), machine_ip="192.0.2.1"))
        db.commit()

    pending = client.get("/api/daily-summary", params={**RANGE, "only_missing": True})
    assert pending.headers["X-Daily-Summary-Source"] == "live"
    assert pending.json()["total_count"] == 0
    result = backfill(path)
    assert result.returncode == 0, result.stdout + result.stderr
    rebuilt = client.get("/api/daily-summary", params={**RANGE, "only_missing": True})
    assert rebuilt.headers["X-Daily-Summary-Source"] == "stored"
    assert rebuilt.json() == pending.json()


def test_editing_a_shift_definition_invalidates_stored_late_arrivals(client, summary_database):
    path, engine = summary_database
    day = date.fromisoformat(DAY)
    with Session(engine) as db:
        db.add_all([
            ShiftDefinition(shift_code="N", start_time=time(8), end_time=time(17), is_night_shift=False),
            EmployeeDailyShifts(employee_id="E1", shift_code="N", work_date=day),
            *[AttendanceLog(employee_id="E1", attendance_date=day,
                            attendance_time=datetime(2026, 9, 10, hour), machine_ip="192.0.2.1")
              for hour in (9, 17)],
        ])
        db.commit()
    result = backfill(path)
    assert result.returncode == 0, result.stdout + result.stderr
    params = {**RANGE, "late_arrival": True}
    assert client.get("/api/daily-summary", params=params).json()["total_count"] == 1

    changed = client.put("/api/shifts/N", json={"start_time": "09:00:00"})
    assert changed.status_code == 200, changed.text

    pending = client.get("/api/daily-summary", params=params)
    assert pending.headers["X-Daily-Summary-Source"] == "live"
    assert pending.json()["total_count"] == 0


def test_employee_department_change_recalculates_effective_shift(client, summary_database):
    path, engine = summary_database
    with Session(engine) as db:
        db.add(EmployeeLocalRegistry(employee_id="E1", source_status="excel_synced", department="Office"))
        db.commit()
    result = backfill(path)
    assert result.returncode == 0, result.stdout + result.stderr
    params = {**RANGE, "shift": "N12", "only_missing": True}
    assert client.get("/api/daily-summary", params=params).json()["total_count"] == 0

    changed = client.put("/api/employees/E1", json={"department": "Xưởng 1一部"})
    assert changed.status_code == 200, changed.text

    pending = client.get("/api/daily-summary", params=params)
    assert pending.headers["X-Daily-Summary-Source"] == "live"
    assert [row["employee_id"] for row in pending.json()["items"]] == ["E1"]


def test_new_daily_shift_reassigns_an_existing_overnight_raw_log(client, summary_database):
    path, engine = summary_database
    with Session(engine) as db:
        db.add(AttendanceLog(employee_id="NIGHT", attendance_date=date(2026, 9, 11),
                             attendance_time=datetime(2026, 9, 11, 5), machine_ip="192.0.2.1"))
        db.commit()
    result = backfill(path)
    assert result.returncode == 0, result.stdout + result.stderr
    initial = client.get("/api/daily-summary", params=RANGE)
    assert initial.headers["X-Daily-Summary-Source"] == "stored"
    assert initial.json()["total_count"] == 0

    with Session(engine) as db:
        db.add(EmployeeDailyShifts(employee_id="NIGHT", work_date=date.fromisoformat(DAY), shift_code="D"))
        db.commit()

    pending = client.get("/api/daily-summary", params=RANGE)
    assert pending.headers["X-Daily-Summary-Source"] == "live"
    assert pending.json()["items"][0]["last_tap"] == "2026-09-11T05:00:00"


def test_application_worker_rebuilds_today_after_raw_logs_commit(client, summary_database, monkeypatch):
    from config import config

    _, engine = summary_database
    monkeypatch.setattr("database.engine", engine)
    monkeypatch.setattr(type(config), "DAILY_SUMMARY_POLL_SECONDS", 0.05, raising=False)
    today = date.today()
    params = {"start_date": str(today), "end_date": str(today), "late_arrival": True}

    def wait_for_stored(running_client):
        until = monotonic() + 4
        while monotonic() < until:
            response = running_client.get("/api/daily-summary", params=params)
            if response.headers.get("X-Daily-Summary-Source") == "stored":
                return response.json()
            sleep(0.05)
        pytest.fail("today did not become available from the stored Daily Summary")

    with TestClient(client.app) as running_client:
        assert wait_for_stored(running_client)["total_count"] == 0
        with Session(engine) as db:
            db.add_all(AttendanceLog(employee_id="LIVE", attendance_date=today,
                                     attendance_time=datetime.combine(today, time(hour)), machine_ip="192.0.2.1")
                       for hour in (9, 17))
            db.commit()
        assert wait_for_stored(running_client)["items"][0]["minutes_late"] == 60


def test_shadow_compares_the_stored_page_while_serving_the_live_report(client, summary_database, monkeypatch):
    from config import config

    path, engine = summary_database
    monkeypatch.setattr(type(config), "DAILY_SUMMARY_MODE", "shadow")
    monkeypatch.setattr(type(config), "DAILY_SUMMARY_SHADOW_SAMPLE", 1.0, raising=False)
    with Session(engine) as db:
        db.add(EmployeeLocalRegistry(employee_id="ABSENT", source_status="excel_synced"))
        db.commit()
    result = backfill(path)
    assert result.returncode == 0, result.stdout + result.stderr

    response = client.get("/api/daily-summary", params={**RANGE, "only_missing": True})
    assert response.headers["X-Daily-Summary-Source"] == "live"
    assert response.headers["X-Daily-Summary-Comparison"] == "match"
    assert [row["employee_id"] for row in response.json()["items"]] == ["ABSENT"]


def test_offboarding_removes_a_generated_absence_from_the_report(client, summary_database, monkeypatch):
    class FakeAttendanceMachine:
        def __init__(self, *args, **kwargs):
            self.employees = {"LEAVING"}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get_employee_ids(self):
            return self.employees, set()

        def get_manager_ids(self):
            return set()

        def delete_employee(self, employee_id):
            self.employees.remove(employee_id)

    monkeypatch.setattr("features.machines.service.HanvonClient", FakeAttendanceMachine)
    path, engine = summary_database
    with Session(engine) as db:
        db.add(EmployeeLocalRegistry(employee_id="LEAVING", source_status="excel_synced"))
        db.commit()
    result = backfill(path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert client.get("/api/daily-summary", params=RANGE).json()["total_count"] == 1

    removed = client.delete("/api/machines/192.0.2.1/employees/LEAVING")
    assert removed.status_code == 200, removed.text

    pending = client.get("/api/daily-summary", params=RANGE)
    assert pending.headers["X-Daily-Summary-Source"] == "live"
    assert pending.json()["total_count"] == 0


def test_rolling_back_a_raw_log_keeps_the_previously_published_day_ready(client, summary_database):
    path, engine = summary_database
    result = backfill(path)
    assert result.returncode == 0, result.stdout + result.stderr
    with Session(engine) as db:
        db.add(AttendanceLog(employee_id="ROLLED-BACK", attendance_date=date.fromisoformat(DAY),
                             attendance_time=datetime(2026, 9, 10, 9), machine_ip="192.0.2.1"))
        db.flush()
        db.rollback()

    response = client.get("/api/daily-summary", params=RANGE)
    assert response.headers["X-Daily-Summary-Source"] == "stored"
    assert response.json()["items"] == []


def test_parallel_backfills_leave_one_result_per_employee_and_work_date(client, summary_database):
    path, engine = summary_database
    with Session(engine) as db:
        db.add(EmployeeLocalRegistry(employee_id="E1", source_status="excel_synced"))
        db.commit()

    with ThreadPoolExecutor(max_workers=2) as threads:
        results = list(threads.map(backfill, (path, path)))
    for result in results:
        assert result.returncode == 0, result.stdout + result.stderr

    response = client.get("/api/daily-summary", params=RANGE)
    assert response.headers["X-Daily-Summary-Source"] == "stored"
    assert response.json()["total_count"] == 1
    assert [row["employee_id"] for row in response.json()["items"]] == ["E1"]
