from copy import copy
from datetime import date, datetime
from io import BytesIO

import pytest
from openpyxl import load_workbook
from sqlalchemy.orm import Session

from config import config
from database import AttendanceLog, EmployeeLocalRegistry
from features.daily_summary import export_service
from features.daily_summary.export_service import (
    _sheet2_headers,
    _sheet1_indicators,
    _sheet1_values,
)


@pytest.fixture
def day_summary():
    return {
        "first": "08:00",
        "last": "17:00",
        "lunch_out_str": "11:30",
        "lunch_in_str": "12:15",
        "lunch_late_minutes": 15,
        "std": 8.0,
        "ot": 1.0,
        "late": 0,
        "early": 0,
        "shift_code": "N",
    }


@pytest.mark.parametrize("view_mode", ["time", "hours", "both"])
def test_sheet1_includes_lunch_taps_with_aligned_values(day_summary, view_mode):
    indicators = _sheet1_indicators(view_mode)
    values = _sheet1_values(day_summary, view_mode)

    assert len(indicators) == len(values)
    assert values[indicators.index("Ra trưa")] == "11:30"
    assert values[indicators.index("Vào trưa")] == "12:15"
    assert values[indicators.index("Ăn trưa quá giờ (phút)")] == 15


def test_sheet2_includes_lunch_late_minutes_column():
    headers = _sheet2_headers()

    assert "Ăn trưa quá giờ (phút)" in headers
    assert headers.index("Ăn trưa quá giờ (phút)") == headers.index("Trạng thái trưa") + 1


def test_streamed_export_preserves_employee_text_in_all_sheets(client, db_session, monkeypatch):
    monkeypatch.setattr(config, "DAILY_SUMMARY_EXPORT_WRITER", "xlsxwriter")
    work_date = date(2026, 9, 10)
    db_session.add(EmployeeLocalRegistry(
        employee_id="000123",
        full_emp_id="00001234567890123456",
        emp_name="=B1",
        department="https://example.com",
        group_name="{=B1}",
        source_status="excel_synced",
    ))
    db_session.add(AttendanceLog(
        employee_id="000123", attendance_date=work_date,
        attendance_time=datetime(2026, 9, 10, 8), machine_ip="10.0.0.1",
    ))
    db_session.flush()
    connection = db_session.connection()
    monkeypatch.setattr(export_service, "SessionLocal", lambda: Session(bind=connection))

    started = client.post("/api/daily-summary/export", params={
        "start_date": work_date.isoformat(), "end_date": work_date.isoformat(), "view_mode": "both",
    })
    assert started.status_code == 200
    download = client.get("/api/daily-summary/export/download", params={"job_id": started.json()["job_id"]})
    assert download.status_code == 200

    workbook = load_workbook(BytesIO(download.content))
    try:
        for sheet in workbook.worksheets:
            cells = sheet[2][:5]
            assert [cell.value for cell in cells] == [
                "000123", "00001234567890123456", "=B1", "https://example.com", "{=B1}",
            ]
            assert all(cell.data_type == "s" and cell.hyperlink is None for cell in cells)
    finally:
        workbook.close()


def _effective_widths(sheet):
    return [
        dimension.width
        for dimension in sheet.column_dimensions.values()
        for _ in range(dimension.min, dimension.max + 1)
    ]


@pytest.mark.parametrize("view_mode", ["time", "hours", "both"])
def test_downloaded_streamed_workbook_matches_legacy_workbook(client, db_session, monkeypatch, view_mode):
    for employee_id, taps in [("0001", [(7, 45), (11, 18), (12, 20), (17, 4)]), ("0002", [])]:
        db_session.add(EmployeeLocalRegistry(
            employee_id=employee_id, full_emp_id=f"9000{employee_id}",
            department="Xưởng 1\nPhòng 2", source_status="excel_synced",
        ))
        db_session.add_all(
            AttendanceLog(
                employee_id=employee_id, attendance_date=date(2026, 11, 25),
                attendance_time=datetime(2026, 11, 25, hour, minute), machine_ip="192.0.2.1",
            )
            for hour, minute in taps
        )
    db_session.flush()
    connection = db_session.connection()
    monkeypatch.setattr(export_service, "SessionLocal", lambda: Session(bind=connection))

    def download(writer):
        monkeypatch.setattr(config, "DAILY_SUMMARY_EXPORT_WRITER", writer)
        started = client.post("/api/daily-summary/export", params={
            "start_date": "2026-11-25", "end_date": "2026-11-26", "view_mode": view_mode,
        })
        assert started.status_code == 200
        response = client.get("/api/daily-summary/export/download", params={"job_id": started.json()["job_id"]})
        assert response.status_code == 200
        return load_workbook(BytesIO(response.content))

    legacy, streamed = download("openpyxl"), download("xlsxwriter")
    try:
        assert streamed.sheetnames == legacy.sheetnames == [
            "Attendance Export", "Thông tin chi tiết", "Bảng công 25.11-26.11",
        ]
        for old_sheet, new_sheet in zip(legacy.worksheets, streamed.worksheets, strict=True):
            assert new_sheet.dimensions == old_sheet.dimensions
            assert _effective_widths(new_sheet) == pytest.approx(_effective_widths(old_sheet), abs=0.075)
            for old_row, new_row in zip(old_sheet.rows, new_sheet.rows, strict=True):
                for old, new in zip(old_row, new_row, strict=True):
                    assert new.value == old.value
                    if new.value is not None:
                        assert new.data_type == old.data_type
                    assert new.number_format == old.number_format
                    assert copy(new.alignment) == copy(old.alignment)
                    for side in ("left", "right", "top", "bottom"):
                        assert getattr(new.border, side) == getattr(old.border, side)
                    assert new.fill.patternType == old.fill.patternType
                    assert new.font.bold == old.font.bold
                    if old.font.bold:
                        assert new.fill.fgColor == old.fill.fgColor
                        assert new.font.color == old.font.color
    finally:
        legacy.close()
        streamed.close()


def test_downloaded_daily_summary_centers_and_borders_all_sheets(client, db_session, monkeypatch):
    work_date = date(2026, 9, 10)
    db_session.add(EmployeeLocalRegistry(employee_id="EXPORT-001", source_status="excel_synced"))
    db_session.add(AttendanceLog(
        employee_id="EXPORT-001", attendance_date=work_date,
        attendance_time=datetime(2026, 9, 10, 8), machine_ip="10.0.0.1",
    ))
    db_session.flush()
    connection = db_session.connection()
    monkeypatch.setattr(export_service, "SessionLocal", lambda: Session(bind=connection))

    response = client.post("/api/daily-summary/export", params={
        "start_date": work_date.isoformat(), "end_date": work_date.isoformat(), "view_mode": "both",
    })
    assert response.status_code == 200
    download = client.get("/api/daily-summary/export/download", params={"job_id": response.json()["job_id"]})
    assert download.status_code == 200

    workbook = load_workbook(BytesIO(download.content))
    assert len(workbook.worksheets) == 3
    for sheet in workbook.worksheets:
        assert sheet["A2"].value == "EXPORT-001"
        assert sheet["A1"].font.bold
        assert sheet["A1"].fill.patternType == "solid"
        for row in sheet.iter_rows():
            for cell in row:
                assert cell.alignment.horizontal == "center"
                assert cell.alignment.vertical == "center"
                assert all(
                    getattr(cell.border, side).style in {"thin", "medium"}
                    for side in ("left", "right", "top", "bottom")
                )


def test_downloaded_report_applies_default_day_shifts_to_all_employee_sources(client, db_session, monkeypatch):
    work_date = date(2026, 11, 25)
    for employee, source, department in [
        ("WORKSHOP", "log_only", "X\u01b0\u1edfng 1\u4e00\u90e8"),
        ("OTHER", "machine_only", None),
    ]:
        db_session.add(EmployeeLocalRegistry(
            employee_id=employee, source_status=source, department=department,
        ))
        db_session.add_all(
            AttendanceLog(
                employee_id=employee, attendance_date=work_date,
                attendance_time=datetime(2026, 11, 25, hour, minute), machine_ip="10.0.0.1",
            )
            for hour, minute in ((7, 39), (22, 30))
        )
    db_session.flush()
    connection = db_session.connection()
    monkeypatch.setattr(export_service, "SessionLocal", lambda: Session(bind=connection))

    response = client.post("/api/daily-summary/export", params={
        "start_date": work_date.isoformat(), "end_date": work_date.isoformat(), "view_mode": "both",
    })
    assert response.status_code == 200
    download = client.get("/api/daily-summary/export/download", params={"job_id": response.json()["job_id"]})
    assert download.status_code == 200

    with BytesIO(download.content) as content:
        workbook = load_workbook(content, read_only=True)
        headers, *rows = workbook.worksheets[1].values
        workbook.close()

    shift = headers.index("M\u00e3 c\u00f4ng")
    work = headers.index("Gi\u1edd C\u00f4ng")
    overtime = headers.index("T\u0103ng Ca")
    assert {row[0]: (row[shift], row[work], row[overtime]) for row in rows} == {
        "WORKSHOP": ("N12", 12, 0),
        "OTHER": ("N", 8, 5.5),
    }
