from datetime import date, datetime
from io import BytesIO

from openpyxl import load_workbook

from database import AttendanceLog, EmployeeDailyShifts, EmployeeLocalRegistry, EmployeeMetadata


def test_employee_exact_search_matches_whole_codes_without_dropping_leading_zeroes(client, db_session):
    db_session.add_all([
        EmployeeLocalRegistry(employee_id="00123"),
        EmployeeLocalRegistry(employee_id="001234"),
        EmployeeLocalRegistry(employee_id="123"),
        EmployeeLocalRegistry(employee_id="E9", full_emp_id="00123"),
    ])
    db_session.flush()

    response = client.get("/api/employees", params={"search": " 00123 ", "search_mode": "exact_id"})
    assert response.status_code == 200
    assert [row["employee_id"] for row in response.json()["items"]] == ["00123", "E9"]


def test_employee_prefix_search_treats_special_characters_as_literal(client, db_session):
    db_session.add_all([
        EmployeeLocalRegistry(employee_id="A%_[!210"),
        EmployeeLocalRegistry(employee_id="AXX[!219"),
        EmployeeLocalRegistry(employee_id="BA%_[!210"),
        EmployeeLocalRegistry(employee_id="E9", full_emp_id="A%_[!999"),
    ])
    db_session.flush()

    response = client.get("/api/employees", params={"search": "a%_[!", "search_mode": "id_prefix"})
    assert response.status_code == 200
    assert [row["employee_id"] for row in response.json()["items"]] == ["A%_[!210", "E9"]


def test_employee_export_applies_the_same_exact_code_filter_as_the_list(client, db_session):
    db_session.add_all([
        EmployeeLocalRegistry(employee_id="2001", full_emp_id="NY007"),
        EmployeeLocalRegistry(employee_id="2002", full_emp_id="NY0070"),
    ])
    for employee, hour in (("2001", 8), ("2001", 17), ("2002", 18)):
        tap = datetime(2026, 9, 10, hour)
        db_session.add(AttendanceLog(employee_id=employee, attendance_date=tap.date(),
                                     attendance_time=tap, machine_ip="192.0.2.1"))
    db_session.flush()
    params = {"search": "NY007", "search_mode": "exact_id"}

    response = client.get("/api/employees/export", params=params)
    assert response.status_code == 200
    workbook = load_workbook(BytesIO(response.content), read_only=True)
    try:
        assert [(row[0], row[8]) for row in workbook["Employees"].iter_rows(min_row=2, values_only=True)] == [
            ("2001", datetime(2026, 9, 10, 17)),
        ]
    finally:
        workbook.close()


def test_raw_logs_exact_code_finds_an_alias_and_an_unregistered_machine_code(client, db_session):
    code = "987654321012"
    db_session.add(EmployeeMetadata(employee_id="META9", full_emp_id=code))
    tap = datetime(2026, 9, 10, 8)
    for employee in ("META9", code, code + "0"):
        db_session.add(AttendanceLog(employee_id=employee, attendance_date=tap.date(),
                                     attendance_time=tap, machine_ip="192.0.2.1"))
    db_session.flush()

    response = client.get("/api/logs", params={"employee_id": code, "search_mode": "exact_id"})
    assert response.status_code == 200
    assert [row["employee_id"] for row in response.json()["items"]] == [code, "META9"]


def test_daily_summary_exact_search_does_not_include_absences_for_similar_codes(client, db_session):
    db_session.add_all(EmployeeLocalRegistry(employee_id=code, source_status="excel_synced")
                       for code in ("E012", "E0123"))
    db_session.flush()
    params = {"start_date": "2026-09-10", "end_date": "2026-09-11", "employee_id": "E012", "size": 1}

    exact = client.get("/api/daily-summary", params={**params, "search_mode": "exact_id", "page": 2})
    assert exact.status_code == 200
    assert exact.json()["total_count"] == 2
    assert [(row["employee_id"], row["attendance_date"]) for row in exact.json()["items"]] == [("E012", "2026-09-10")]
    assert client.get("/api/daily-summary", params=params).json()["total_count"] == 4


def test_daily_summary_detail_opens_the_selected_employee_even_when_codes_overlap(client, db_session):
    day = date(2026, 9, 10)
    db_session.add(EmployeeLocalRegistry(employee_id="E0123", full_emp_id="E012"))
    for employee in ("E012", "E0123"):
        db_session.add(EmployeeDailyShifts(employee_id=employee, work_date=day, shift_code="D"))
        for tap in (datetime(2026, 9, 10, 20), datetime(2026, 9, 11, 5)):
            db_session.add(AttendanceLog(employee_id=employee, attendance_date=tap.date(),
                                         attendance_time=tap, machine_ip="192.0.2.1"))
    db_session.flush()

    response = client.get("/api/daily-summary/detail", params={
        "employee_id": "E012", "work_date": str(day), "exact_employee": True,
    })
    assert response.status_code == 200
    assert [(row["employee_id"], row["attendance_time"]) for row in response.json()] == [
        ("E012", "2026-09-10T20:00:00"), ("E012", "2026-09-11T05:00:00"),
    ]
