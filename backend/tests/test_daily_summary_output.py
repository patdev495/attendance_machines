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
        response = client.get("/api/daily-summary/export/download", params={"job_id": response.json()["job_id"]})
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


def test_web_and_excel_report_two_minutes_over_the_lunch_limit(client, db_session, download_report):
    add_employee_day(
        db_session,
        "LUNCH-OVER",
        [
            datetime.combine(WORK_DATE, time(hour, minute))
            for hour, minute in [(7, 40), (11, 18), (12, 20), (17, 4)]
        ],
    )
    db_session.flush()

    (item,) = read_report(client)["items"]
    assert item["lunch_duration_minutes"] == 62
    assert item["lunch_late_minutes"] == 2

    overview, details, _ = download_report("both")
    detail = rows_by_employee(details)["LUNCH-OVER"]
    assert detail["Ăn trưa quá giờ (phút)"] == 2
    indicators = {row[6]: row[7] for row in overview[1:] if row[0] == "LUNCH-OVER"}
    assert indicators["Ăn trưa quá giờ (phút)"] == 2


@pytest.mark.parametrize("view_mode", ["time", "hours", "both"])
def test_web_and_excel_apply_two_hour_checkout_threshold(client, db_session, download_report, view_mode):
    for employee_id, times in {
        "BEFORE": [(7, 45), (7, 55)],
        "BELOW": [(8, 15), (9, 59, 59)],
        "EXACT": [(7, 50), (10, 0)],
        "LATER": [(7, 50), (10, 0), (16, 40)],
        "CLOSE": [(10, 1), (10, 3)],
        "SINGLE": [(10, 15)],
        "DUPLICATE": [(16, 45), (16, 45)],
        "ABSENT": [],
    }.items():
        add_employee_day(
            db_session, employee_id, [datetime.combine(WORK_DATE, time(*tap)) for tap in times],
        )
    db_session.flush()

    report = read_report(client)
    assert report["total_count"] == 8
    actual = {
        item["employee_id"]: (
            item["work_status"], item["first_tap"], item["last_tap"],
            item["minutes_late"], item["minutes_early_leave"], item["note"],
        )
        for item in report["items"]
    }
    assert actual == {
        "BEFORE": ("MISSING_WORK_OUT", "2026-11-25T07:45:00", None, 0, 0, "Missing Check-out"),
        "BELOW": ("MISSING_WORK_OUT", "2026-11-25T08:15:00", None, 15, 0, "Missing Check-out"),
        "EXACT": ("OK", "2026-11-25T07:50:00", "2026-11-25T10:00:00", 0, 420, ""),
        "LATER": ("OK", "2026-11-25T07:50:00", "2026-11-25T16:40:00", 0, 20, ""),
        "CLOSE": ("OK", "2026-11-25T10:01:00", "2026-11-25T10:03:00", 121, 417, ""),
        "SINGLE": ("MISSING_WORK_OUT", "2026-11-25T10:15:00", None, 135, 0, "Missing Check-out"),
        "DUPLICATE": ("MISSING_WORK_IN", None, "2026-11-25T16:45:00", 0, 15, "Missing Check-in"),
        "ABSENT": ("ABSENT", None, None, 0, 0, "Vắng"),
    }
    for filters, expected in [
        ({"early_departure": True}, {"EXACT", "LATER", "CLOSE", "DUPLICATE"}),
        ({"late_arrival": True}, {"BELOW", "CLOSE", "SINGLE"}),
        ({"only_missing": True}, {"BEFORE", "BELOW", "SINGLE", "DUPLICATE", "ABSENT"}),
        ({"min_hours": 0.5}, {"EXACT", "LATER"}),
    ]:
        filtered = read_report(client, **filters)
        assert filtered["total_count"] == len(expected)
        assert {item["employee_id"] for item in filtered["items"]} == expected
    past_last_page = read_report(client, page=2)
    assert past_last_page["total_count"] == 8
    assert past_last_page["items"] == []
    early_second_page = read_report(client, early_departure=True, page=2, size=2)
    assert early_second_page["total_count"] == 4
    assert [item["employee_id"] for item in early_second_page["items"]] == ["EXACT", "LATER"]

    overview, details, totals = download_report(view_mode)
    detail_rows = rows_by_employee(details)
    total_rows = rows_by_employee(totals)
    assert {
        employee_id: (row["Giờ In"], row["Giờ Out"], row["Về sớm (phút)"], row["Ghi chú"])
        for employee_id, row in detail_rows.items()
    } == {
        "BEFORE": ("07:45", "-", 0, "Missing Check-out"),
        "BELOW": ("08:15", "-", 0, "Missing Check-out"),
        "EXACT": ("07:50", "10:00", 420, None),
        "LATER": ("07:50", "16:40", 20, None),
        "CLOSE": ("10:01", "10:03", 417, None),
        "SINGLE": ("10:15", "-", 0, "Missing Check-out"),
        "DUPLICATE": ("-", "16:45", 15, "Missing Check-in"),
        "ABSENT": ("-", "-", 0, None),
    }
    assert {
        employee_id: row["Tổng số lần về sớm"]
        for employee_id, row in total_rows.items()
    } == {"BEFORE": 0, "BELOW": 0, "EXACT": 1, "LATER": 1, "CLOSE": 1, "SINGLE": 0, "DUPLICATE": 1, "ABSENT": 0}
    assert detail_rows["BELOW"]["Giờ Công"] == 0
    assert detail_rows["EXACT"]["Giờ Công"] == 1
    assert total_rows["BELOW"]["Tổng Giờ Công"] == 0
    indicators = {row[6]: row[7] for row in overview[1:] if row[0] == "BELOW"}
    assert indicators["Về sớm (phút)"] == 0
    assert ("Giờ Out" in indicators) == (view_mode != "hours")
    assert ("Giờ Công" in indicators) == (view_mode != "time")


def test_web_and_excel_keep_overnight_checkout_on_the_shift_work_date(client, db_session, download_report):
    db_session.add(ShiftDefinition(
        shift_code="LATE-NIGHT", start_time=time(23), end_time=time(8), is_night_shift=True,
        break_hours=1, work_hours=8, standard_hours=8,
    ))
    for employee_id, shift, taps in [
        ("BELOW", "D", [(0, 19, 50), (0, 21, 59, 59)]),
        ("EXACT", "D", [(0, 19, 50), (0, 22, 0)]),
        ("LATER", "D", [(0, 19, 50), (0, 22, 0), (1, 4, 45)]),
        ("SINGLE", "D", [(1, 2, 0)]),
        ("MIDNIGHT-BELOW", "LATE-NIGHT", [(0, 22, 50), (1, 0, 59, 59)]),
        ("MIDNIGHT-EXACT", "LATE-NIGHT", [(0, 22, 50), (1, 1, 0)]),
    ]:
        add_employee_day(
            db_session, employee_id,
            [datetime.combine(WORK_DATE + timedelta(days=offset), time(*clock)) for offset, *clock in taps],
            shift=shift,
        )
    add_employee_day(db_session, "WORKSHOP", [
        datetime.combine(WORK_DATE, time(19, 50)),
        datetime.combine(WORK_DATE, time(22)),
    ], shift="D", department="Xưởng 1一部")
    db_session.flush()

    web = {item["employee_id"]: item for item in read_report(client)["items"]}
    assert {item["attendance_date"] for item in web.values()} == {"2026-11-25"}
    assert {
        employee_id: (item["work_status"], item["last_tap"], item["minutes_early_leave"])
        for employee_id, item in web.items()
    } == {
        "BELOW": ("MISSING_WORK_OUT", None, 0),
        "EXACT": ("OK", "2026-11-25T22:00:00", 420),
        "LATER": ("OK", "2026-11-26T04:45:00", 15),
        "SINGLE": ("MISSING_WORK_IN", "2026-11-26T02:00:00", 180),
        "MIDNIGHT-BELOW": ("MISSING_WORK_OUT", None, 0),
        "MIDNIGHT-EXACT": ("OK", "2026-11-26T01:00:00", 420),
        "WORKSHOP": ("OK", "2026-11-25T22:00:00", 600),
    }
    assert web["MIDNIGHT-BELOW"]["first_tap"] == "2026-11-25T22:50:00"
    assert web["MIDNIGHT-BELOW"]["hours_standard"] == 0
    assert web["MIDNIGHT-BELOW"]["night_subsidy"] == 0
    assert web["WORKSHOP"]["shift"] == "D12"
    assert web["WORKSHOP"]["hours_ot"] == 0

    _, details, totals = download_report("both")
    details, totals = rows_by_employee(details), rows_by_employee(totals)
    assert {row["Ngày"] for row in details.values()} == {"25/11/2026"}
    assert {
        employee_id: (row["Giờ Out"], row["Về sớm (phút)"], row["Ghi chú"])
        for employee_id, row in details.items()
    } == {
        "BELOW": ("-", 0, "Missing Check-out"),
        "EXACT": ("22:00", 420, None),
        "LATER": ("04:45", 15, None),
        "SINGLE": ("02:00", 180, "Missing Check-in"),
        "MIDNIGHT-BELOW": ("-", 0, "Missing Check-out"),
        "MIDNIGHT-EXACT": ("01:00", 420, None),
        "WORKSHOP": ("22:00", 600, None),
    }
    assert totals["MIDNIGHT-BELOW"]["Tổng Giờ Công"] == 0
    assert totals["MIDNIGHT-BELOW"]["Tổng Giờ trợ cấp ca đêm"] == 0
    assert totals["MIDNIGHT-BELOW"]["Tổng số lần về sớm"] == 0
    assert totals["MIDNIGHT-EXACT"]["Tổng số lần về sớm"] == 1
    assert totals["WORKSHOP"]["Tổng Tăng Ca"] == 0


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
    add_employee_day(db_session, "NIGHT-LUNCH-LAST", [
        datetime.combine(WORK_DATE, time(20)), datetime.combine(WORK_DATE, time(23, 30)),
        datetime.combine(next_day, time(1, 1)),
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
    assert web["NIGHT-LUNCH-LAST"]["lunch_in"] == "2026-11-26T01:01:00"
    assert web["NIGHT-LUNCH-LAST"]["last_tap"] == "2026-11-26T01:01:00"
    assert web["NIGHT-LUNCH-LAST"]["minutes_early_leave"] == 239
    assert web["DAY"]["lunch_in"] == "2026-11-25T13:01:00"
    assert web["DAY"]["lunch_late_minutes"] == 0
    assert web["NIGHT"]["lunch_late_minutes"] == 31
    for employee_id in ("DAY", "NIGHT"):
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
    assert details["NIGHT-LUNCH-LAST"]["Vào trưa"] == "01:01"
    assert details["NIGHT-LUNCH-LAST"]["Giờ Out"] == "01:01"
    assert details["NIGHT-LUNCH-LAST"]["Về sớm (phút)"] == 239
    assert details["DAY"]["Vào trưa"] == "13:01"
    assert details["DAY"]["Ăn trưa quá giờ (phút)"] == 0
    assert details["NIGHT"]["Ăn trưa quá giờ (phút)"] == 31
    assert details["NIGHT-BEFORE"]["Về sớm (phút)"] == 0
    assert details["NIGHT-BEFORE"]["Ghi chú"] == "Missing Check-out"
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
