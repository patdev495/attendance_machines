import sys
from pathlib import Path
from datetime import datetime

from sqlalchemy import text

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from database import AttendanceLog


def test_raw_logs_page_newest_id_first_when_timestamps_match(client, db_session):
    timestamp = datetime(2026, 7, 10, 8)
    db_session.add_all([
        AttendanceLog(id=key, employee_id=str(key), attendance_date=timestamp.date(),
                      attendance_time=timestamp, machine_ip="192.0.2.1")
        for key in (101, 103, 102)
    ])
    db_session.flush()
    # A valid deployment index orders equal timestamps by ascending ID.
    db_session.execute(text("DROP INDEX ix_AttendanceLogs_attendance_time"))
    db_session.execute(text(
        'CREATE INDEX raw_logs_machine_export ON "AttendanceLogs" (attendance_time DESC, id ASC)'
    ))

    first = client.get("/api/logs", params={"size": 2, "page": 1}).json()
    second = client.get("/api/logs", params={"size": 2, "page": 2}).json()
    assert [[row["id"] for row in result["items"]] for result in (first, second)] == [
        [103, 102], [101],
    ]


def test_get_date_range_empty(client):
    response = client.get("/api/logs/date-range")
    assert response.status_code == 200
    data = response.json()
    assert data == {"min_date": None, "max_date": None}


def test_get_date_range_with_logs(client, db_session):
    # Add logs
    db_session.add_all([
        AttendanceLog(
            employee_id="E1",
            attendance_date=datetime(2026, 7, 10).date(),
            attendance_time=datetime(2026, 7, 10, 8, 0, 0),
            machine_ip="192.168.1.10"
        ),
        AttendanceLog(
            employee_id="E2",
            attendance_date=datetime(2026, 7, 15).date(),
            attendance_time=datetime(2026, 7, 15, 17, 30, 0),
            machine_ip="192.168.1.10"
        ),
        AttendanceLog(
            employee_id="E3",
            attendance_date=datetime(2026, 7, 12).date(),
            attendance_time=datetime(2026, 7, 12, 12, 0, 0),
            machine_ip="192.168.1.10"
        )
    ])
    db_session.commit()

    response = client.get("/api/logs/date-range")
    assert response.status_code == 200
    data = response.json()
    assert data == {
        "min_date": "2026-07-10",
        "max_date": "2026-07-15"
    }
