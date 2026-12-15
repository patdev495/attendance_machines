from datetime import date, datetime, time, timedelta
from io import BytesIO

import pytest
from openpyxl import load_workbook
from sqlalchemy.orm import Session

from database import AttendanceLog, EmployeeDailyShifts, EmployeeLocalRegistry, ShiftDefinition
from features.daily_summary import export_service


WORK_DATE = date(2026, 11, 25)
PERIOD = {"start_date": WORK_DATE.isoformat(), "end_date": WORK_DATE.isoformat()}


def add_employee_day(db, employee_id, taps, *, shift=None, department=None):
    db.add(EmployeeLocalRegistry(
        employee_id=employee_id, source_status="excel_synced", department=department,
    ))
    if shift:
        db.add(EmployeeDailyShifts(employee_id=employee_id, work_date=WORK_DATE, shift_code=shift))
    db.add_all(
        AttendanceLog(
            employee_id=employee_id, attendance_date=tap.date(), attendance_time=tap,
            machine_ip="192.0.2.1",
        )
        for tap in taps
    )


def read_report(client, **filters):
    response = client.get("/api/daily-summary", params={**PERIOD, **filters})
    assert response.status_code == 200
    return response.json()


@pytest.fixture
def download_report(client, db_session, monkeypatch):
    connection = db_session.connection()
    monkeypatch.setattr(export_service, "SessionLocal", lambda: Session(bind=connection))

    def download(view_mode):
        response = client.post("/api/daily-summary/export", params={**PERIOD, "view_mode": view_mode})
        assert response.status_code == 200
        response = client.get("/api/daily-summary/export/download")
        assert response.status_code == 200
        with BytesIO(response.content) as content:
            workbook = load_workbook(content, read_only=True)
            try:
                assert workbook.sheetnames == [
                    "Attendance Export", "Thông tin chi tiết", "Bảng công 25.11-25.11",
                ]
                return [list(sheet.values) for sheet in workbook.worksheets]
            finally:
                workbook.close()

    return download


def rows_by_employee(sheet):
    headers, *rows = sheet
    return {row[0]: dict(zip(headers, row, strict=True)) for row in rows}


@pytest.mark.parametrize("view_mode", ["time", "hours", "both"])
def test_web_and_excel_preserve_current_missing_tap_results(client, db_session, download_report, view_mode):
    for employee_id, times in {
        "BEFORE": [(7, 45), (7, 55)],
        "SHORT": [(7, 59), (8, 2)],
        "EXACT": [(7, 59), (8, 4)],
        "SINGLE": [(16, 45)],
        "DUPLICATE": [(8, 5), (8, 5)],
        "ABSENT": [],
    }.items():
        add_employee_day(
            db_session, employee_id, [datetime.combine(WORK_DATE, time(*tap)) for tap in times],
        )
    db_session.flush()

    report = read_report(client)
    assert report["total_count"] == 6
    actual = {
        item["employee_id"]: (
            item["work_status"], item["first_tap"], item["last_tap"],
            item["minutes_late"], item["minutes_early_leave"], item["note"],
        )
        for item in report["items"]
    }
    assert actual == {
        "BEFORE": ("MISSING_WORK_OUT", "2026-11-25T07:45:00", None, 0, 0, "Missing Check-out"),
        "SHORT": ("OK", "2026-11-25T07:59:00", "2026-11-25T08:02:00", 0, 538, ""),
        "EXACT": ("OK", "2026-11-25T07:59:00", "2026-11-25T08:04:00", 0, 536, ""),
        "SINGLE": ("MISSING_WORK_IN", None, "2026-11-25T16:45:00", 0, 15, "Missing Check-in"),
        "DUPLICATE": ("MISSING_WORK_OUT", "2026-11-25T08:05:00", None, 5, 0, "Missing Check-out"),
        "ABSENT": ("ABSENT", None, None, 0, 0, "Vắng"),
    }
    for filters, expected in [
        ({"early_departure": True}, {"SHORT", "EXACT", "SINGLE"}),
        ({"late_arrival": True}, {"DUPLICATE"}),
        ({"only_missing": True}, {"BEFORE", "SINGLE", "DUPLICATE", "ABSENT"}),
    ]:
        filtered = read_report(client, **filters)
        assert filtered["total_count"] == len(expected)
        assert {item["employee_id"] for item in filtered["items"]} == expected
    past_last_page = read_report(client, page=2)
    assert past_last_page["total_count"] == 6
    assert past_last_page["items"] == []

    overview, details, totals = download_report(view_mode)
    assert {
        employee_id: (row["Giờ In"], row["Giờ Out"], row["Về sớm (phút)"], row["Ghi chú"])
        for employee_id, row in rows_by_employee(details).items()
    } == {
        "BEFORE": ("07:45", "07:55", 545, None),
        "SHORT": ("07:59", "-", 0, "Missing Check-out"),
        "EXACT": ("07:59", "08:04", 536, None),
        "SINGLE": ("-", "16:45", 15, "Missing Check-in"),
        "DUPLICATE": ("08:05", "-", 0, "Missing Check-out"),
        "ABSENT": ("-", "-", 0, None),
    }
    assert {
        employee_id: row["Tổng số lần về sớm"]
        for employee_id, row in rows_by_employee(totals).items()
    } == {"BEFORE": 1, "SHORT": 0, "EXACT": 1, "SINGLE": 1, "DUPLICATE": 0, "ABSENT": 0}
    indicators = {row[6]: row[7] for row in overview[1:] if row[0] == "SHORT"}
    assert indicators["Về sớm (phút)"] == 0
    assert ("Giờ Out" in indicators) == (view_mode != "hours")
    assert ("Giờ Công" in indicators) == (view_mode != "time")


def test_web_and_excel_report_leave_breaks_and_assigned_shift_totals(client, db_session, download_report):
    db_session.add_all([
        ShiftDefinition(
            shift_code="NIGHT-H", start_time=time(20), end_time=time(5), is_night_shift=True,
            break_hours=1, work_hours=8, standard_hours=8, shift_category="HOLIDAY",
        ),
        ShiftDefinition(
            shift_code="ROT", start_time=time(8), end_time=time(17),
            break_hours=1, work_hours=8, standard_hours=8, workday_base=10, shift_category="ROTATION",
        ),
        ShiftDefinition(shift_code="P", leave_hours_p=8, standard_hours=8),
    ])
    next_day = WORK_DATE + timedelta(days=1)
    add_employee_day(db_session, "NIGHT", [
        datetime.combine(WORK_DATE, time(20)), datetime.combine(WORK_DATE, time(23, 30)),
        datetime.combine(next_day, time(1, 1)), datetime.combine(next_day, time(6, 30)),
    ], shift="NIGHT-H")
    add_employee_day(db_session, "DAY", [
        datetime.combine(WORK_DATE, time(8)), datetime.combine(WORK_DATE, time(12, 56)),
        datetime.combine(WORK_DATE, time(13, 1)), datetime.combine(WORK_DATE, time(18, 30)),
    ], shift="ROT")
    add_employee_day(db_session, "WORKSHOP", [
        datetime.combine(WORK_DATE, time(8)), datetime.combine(WORK_DATE, time(21, 30)),
    ], department="Xưởng 1一部")
    add_employee_day(db_session, "NIGHT-BEFORE", [
        datetime.combine(WORK_DATE, time(19, 45)), datetime.combine(WORK_DATE, time(19, 55)),
    ], shift="D")
    add_employee_day(db_session, "LEAVE-SWIPE", [datetime.combine(WORK_DATE, time(8))], shift="P")
    add_employee_day(db_session, "LEAVE-NONE", [], shift="P")
    db_session.flush()

    web = {item["employee_id"]: item for item in read_report(client)["items"]}
    assert web["NIGHT"]["lunch_in"] == "2026-11-26T01:01:00"
    assert web["NIGHT"]["night_subsidy"] == 6
    assert web["DAY"]["lunch_in"] == "2026-11-25T13:01:00"
    for employee_id in ("DAY", "NIGHT"):
        assert web[employee_id]["lunch_late_minutes"] == 1
        assert web[employee_id]["hours_standard"] == 8
        assert web[employee_id]["hours_ot"] == 1.5
    assert web["NIGHT-BEFORE"]["work_status"] == "MISSING_WORK_OUT"
    assert (web["WORKSHOP"]["shift"], web["WORKSHOP"]["work_hours"], web["WORKSHOP"]["hours_ot"]) == ("N12", 12, 0)
    for employee_id in ("LEAVE-SWIPE", "LEAVE-NONE"):
        assert web[employee_id]["work_status"] == "LEAVE"
        assert web[employee_id]["hours_p"] == 8
    assert web["LEAVE-SWIPE"]["last_tap"] == "2026-11-25T08:00:00"

    _, details, totals = download_report("both")
    details = rows_by_employee(details)
    totals = rows_by_employee(totals)
    assert details["NIGHT"]["Vào trưa"] == "01:01"
    assert details["DAY"]["Vào trưa"] == "13:01"
    assert details["NIGHT-BEFORE"]["Về sớm (phút)"] == 545
    assert details["LEAVE-SWIPE"]["Giờ Out"] == "-"
    assert details["LEAVE-NONE"]["Ghi chú"] == "P"
    assert totals["LEAVE-SWIPE"]["Nghỉ Phép (P)"] == 1
    assert totals["LEAVE-NONE"]["Nghỉ Phép (P)"] == 1
    assert totals["WORKSHOP"]["Tổng Ngày Công"] == 1
    assert totals["NIGHT"]["Tổng Giờ trợ cấp ca đêm"] == 6
    assert totals["NIGHT"]["Tổng Giờ ngày nghỉ lễ"] == 8
    assert totals["NIGHT"]["Tổng TC lễ - ca đêm"] == 1.5
    assert totals["DAY"]["Tổng Ngày Công"] == 0.8
    assert totals["DAY"]["Tổng Giờ ngày nghỉ luân phiên"] == 8
    assert totals["DAY"]["Tổng TC luân phiên - ca ngày"] == 1.5
