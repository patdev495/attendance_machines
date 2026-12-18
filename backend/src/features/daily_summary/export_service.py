import logging
import tempfile
from pathlib import Path
from datetime import date, timedelta
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, NamedStyle, PatternFill, Side
from openpyxl.utils import get_column_letter

from database import EmployeeLocalRegistry, EmployeeOffboarding, ShiftDefinition, AttendanceLog, SessionLocal

from features.employees.registry_service import SOURCE_LOG_ONLY
from .day_calculation import calculate_day
from .report_query import build_daily_summary_query
from .export_jobs import ExportCancelled


logger = logging.getLogger(__name__)


def _sheet1_indicators(view_mode: str):
    lunch_indicators = ["Ra trưa", "Vào trưa", "Ăn trưa quá giờ (phút)"]
    if view_mode == "time":
        return ["Giờ In", "Giờ Out", *lunch_indicators, "Đi muộn (phút)", "Về sớm (phút)", "Mã công"]
    if view_mode == "hours":
        return ["Giờ Công", "Tăng Ca", *lunch_indicators, "Đi muộn (phút)", "Về sớm (phút)", "Mã công"]
    return ["Giờ In", "Giờ Out", *lunch_indicators, "Giờ Công", "Tăng Ca", "Đi muộn (phút)", "Về sớm (phút)", "Mã công"]


def _sheet1_values(day_summary: dict, view_mode: str):
    overtime = day_summary["ot"]
    display_overtime = overtime if day_summary.get("offboarded_without_taps") or (
        isinstance(overtime, (int, float)) and overtime > 0
    ) else "-"
    lunch_values = [
        day_summary.get("lunch_out_str", "-"),
        day_summary.get("lunch_in_str", "-"),
        day_summary.get("lunch_late_minutes", "-"),
    ]

    if view_mode == "time":
        return [
            day_summary["first"], day_summary["last"], *lunch_values,
            day_summary["late"], day_summary["early"], day_summary.get("shift_code", "-"),
        ]
    if view_mode == "hours":
        return [
            day_summary["std"], display_overtime, *lunch_values,
            day_summary["late"], day_summary["early"], day_summary.get("shift_code", "-"),
        ]
    return [
        day_summary["first"], day_summary["last"], *lunch_values,
        day_summary["std"], display_overtime, day_summary["late"], day_summary["early"],
        day_summary.get("shift_code", "-"),
    ]


def _sheet2_headers():
    return [
        "Mã máy", "Mã công ty", "Tên nhân viên", "Phòng ban", "Nhóm", "Ngày vào làm",
        "Ngày", "Giờ In", "Giờ Out", "Ra trưa", "Vào trưa", "Phút trưa", "Trạng thái trưa",
        "Ăn trưa quá giờ (phút)",
        "Giờ Công", "Tăng Ca", "Đi muộn (phút)", "Về sớm (phút)", "Mã công",
        "Công tiêu chuẩn", "Giờ trợ cấp ca đêm",
        "Giờ ngày thường", "Giờ ngày nghỉ lễ", "Giờ ngày nghỉ luân phiên",
        "TC thường - ca ngày", "TC lễ - ca ngày", "TC luân phiên - ca ngày",
        "TC thường - ca đêm", "TC lễ - ca đêm", "TC luân phiên - ca đêm", "Ghi chú",
    ]

def run_export_task(start_date: date, end_date: date, view_mode: str, jobs, job_id: str):
    db = None
    wb = None
    result_path = None
    error = None
    cancelled = False
    try:
        jobs.checkpoint(job_id, "fetching", 0)
        db = SessionLocal()

        # Pre-fetch shift rules for extreme performance
        rules_pool = db.query(ShiftDefinition).all()
        jobs.checkpoint(job_id)
        results = build_daily_summary_query(db, start_date, end_date, include_offboarded_period=True).query.all()
        jobs.checkpoint(job_id)
        emp_meta = {employee.employee_id: employee for employee in db.query(EmployeeLocalRegistry)}
        jobs.checkpoint(job_id)
        offboarded_ids = {employee_id for (employee_id,) in db.query(EmployeeOffboarding.employee_id)}
        jobs.checkpoint(job_id)

        # Pre-fetch all raw logs for the export date range
        raw_logs = db.query(AttendanceLog).filter(
            AttendanceLog.attendance_date >= start_date - timedelta(days=1),
            AttendanceLog.attendance_date <= end_date + timedelta(days=1)
        ).all()
        jobs.checkpoint(job_id)
        logs_by_emp_date = {}
        for log in raw_logs:
            jobs.checkpoint(job_id)
            log_date = log.attendance_time.date() if hasattr(log, "attendance_time") and log.attendance_time else getattr(log, "attendance_date", None)
            key = (log.employee_id, log_date)
            if key not in logs_by_emp_date:
                logs_by_emp_date[key] = []
            logs_by_emp_date[key].append(log.attendance_time)

        processed_data = {}
        jobs.checkpoint(job_id, "preparing", 10)

        for row in results:
            jobs.checkpoint(job_id)
            emp_id = row.employee_id
            w_date = row.work_date
            offboarded_without_taps = emp_id in offboarded_ids and not row.tap_count
            if emp_id not in processed_data:
                processed_data[emp_id] = {"days": {}, "name": row.emp_name, "department": row.department}

            effective_shift = row.shift
            full_emp_id = row.full_emp_id
            emp_m = emp_meta.get(emp_id)
            day = calculate_day(
                work_date=w_date,
                shift_code=effective_shift,
                department=row.department or (emp_m.department if emp_m else None),
                rules_pool=rules_pool,
                has_assigned_shift=row.assigned_shift is not None,
                first_tap=row.first_tap,
                last_tap=row.last_tap,
                tap_count=row.tap_count,
                output="excel",
                lunch_logs=(
                    logs_by_emp_date.get((emp_id, w_date), ()),
                    logs_by_emp_date.get((emp_id, w_date + timedelta(days=1)), ()),
                ),
                offboarded_without_taps=offboarded_without_taps,
            )
            lunch = day.lunch
            assert lunch is not None
            lunch_out = lunch["lunch_out"]
            lunch_in = lunch["lunch_in"]
            lunch_duration = lunch["lunch_duration_minutes"]
            lunch_late = lunch["lunch_late_minutes"]
            note = day.note

            if row.tap_count and row.status == SOURCE_LOG_ONLY and emp_id not in offboarded_ids:
                note = f"Chưa xác minh hồ sơ nhân viên. {note}".strip()

            # ── Classify std/ot by shift_category (NORMAL / HOLIDAY / ROTATION)
            #    and day vs night shift. Logic unchanged — only routing results.
            work_normal = work_holiday = work_rotation = 0.0
            ot_normal_day = ot_holiday_day = ot_rotation_day = 0.0
            ot_normal_night = ot_holiday_night = ot_rotation_night = 0.0
            if day.shift_category == "HOLIDAY":
                work_holiday = day.hours_standard
                if day.is_night_shift:
                    ot_holiday_night = day.hours_ot
                else:
                    ot_holiday_day = day.hours_ot
            elif day.shift_category == "ROTATION":
                work_rotation = day.hours_standard
                if day.is_night_shift:
                    ot_rotation_night = day.hours_ot
                else:
                    ot_rotation_day = day.hours_ot
            else:
                work_normal = day.hours_standard
                if day.is_night_shift:
                    ot_normal_night = day.hours_ot
                else:
                    ot_normal_day = day.hours_ot

            processed_data[emp_id]["days"][w_date] = {
                "first": day.first_tap.strftime("%H:%M") if day.first_tap else "-",
                "last": day.last_tap.strftime("%H:%M") if day.last_tap else "-",
                "lunch_out_str": lunch_out.strftime("%H:%M") if lunch_out else "-",
                "lunch_in_str": lunch_in.strftime("%H:%M") if lunch_in else "-",
                "lunch_dur_str": str(lunch_duration) if lunch_duration is not None else "-",
                "lunch_status_str": lunch["lunch_status"],
                "lunch_late_minutes": lunch_late if lunch_late is not None else "-",
                "std": day.hours_standard,
                "ot": day.hours_ot,
                "late": day.minutes_late,
                "early": day.minutes_early_leave,
                "shift": effective_shift,
                "shift_code": effective_shift,
                "note": note,
                "offboarded_without_taps": offboarded_without_taps,
                "night_subsidy": day.night_subsidy,
                "std_expected": day.expected_hours,
                "workday_base": day.workday_base,
                "hp": day.hours_p,
                "hr": day.hours_r,
                "ho": day.hours_o,
                "ht": day.hours_t,
                "hc": day.hours_c,
                "hk": day.hours_k,
                "work_normal": work_normal, "work_holiday": work_holiday, "work_rotation": work_rotation,
                "ot_normal_day": ot_normal_day, "ot_holiday_day": ot_holiday_day, "ot_rotation_day": ot_rotation_day,
                "ot_normal_night": ot_normal_night, "ot_holiday_night": ot_holiday_night, "ot_rotation_night": ot_rotation_night,
            }

            if full_emp_id:
                processed_data[emp_id]["full_id"] = full_emp_id

        sorted_emp_ids = sorted(processed_data.keys())

        dates_list = []
        curr = start_date
        while curr <= end_date:
            dates_list.append(curr)
            curr += timedelta(days=1)

        wb = Workbook()
        grid_line = Side(style="thin", color="FFB8C7D8")
        center = Alignment(horizontal="center", vertical="center", wrap_text=True)
        wb.add_named_style(NamedStyle(
            name="Attendance Data", alignment=center,
            border=Border(left=grid_line, right=grid_line, top=grid_line, bottom=grid_line),
        ))
        wb.add_named_style(NamedStyle(
            name="Attendance Header", alignment=center,
            border=Border(
                left=grid_line, right=grid_line, top=grid_line,
                bottom=Side(style="medium", color="FF587493"),
            ),
            font=Font(bold=True, color="FF19334D"),
            fill=PatternFill(fill_type="solid", fgColor="FFE2EDF8"),
        ))
        ws = wb.active
        if ws is None:
            ws = wb.create_sheet()
        ws.title = "Attendance Export"
        # Column 7 renamed to "Chỉ số", and real "Ghi chú" added at the end
        headers = ["Mã máy", "Mã công ty", "Tên nhân viên", "Phòng ban", "Nhóm", "Ngày vào làm", "Chỉ số"]
        for d in dates_list: headers.append(f"{d.day}/{d.month}")
        headers.append("Ghi chú")
        ws.append(headers)

        for cell in ws[1]:
            cell.style = "Attendance Header"

        jobs.checkpoint(job_id, "sheet1", 20)

        current_row = 2
        # Keep Sheet 1 indicator labels and values aligned across all view modes.
        all_indicators = _sheet1_indicators(view_mode)

        num_rows = len(all_indicators)

        for idx, emp_id in enumerate(sorted_emp_ids):
            jobs.checkpoint(job_id)

            if idx % 5 == 0:
                jobs.checkpoint(job_id, progress=20 + int((idx / len(sorted_emp_ids)) * 30))

            emp_data_info = processed_data[emp_id]
            emp_data = emp_data_info["days"]
            emp_m = emp_meta.get(emp_id)
            emp_name = emp_data_info["name"] or "-"
            emp_dept = emp_data_info["department"] or "-"
            emp_group = emp_m.group_name if emp_m and emp_m.group_name else "-"
            emp_start = emp_m.start_date.strftime("%d/%m/%Y") if emp_m and emp_m.start_date else "-"

            for r_offset in range(num_rows):
                r_idx = current_row + r_offset

                full_id_val = emp_data_info.get("full_id") or "-"
                vals = [emp_id, full_id_val, emp_name, emp_dept, emp_group, emp_start, all_indicators[r_offset]]
                for c_idx, val in enumerate(vals, 1):
                    ws.cell(row=r_idx, column=c_idx, value=val).style = "Attendance Data"

            # Fill in notes in the last column of the first row of each employee block
            notes_str = ""
            for d in dates_list:
                if d in emp_data and emp_data[d].get("note"):
                    if notes_str: notes_str += "; "
                    notes_str += f"{d.day}/{d.month}: {emp_data[d]['note']}"

            notes_col = len(dates_list) + 8
            ws.cell(row=current_row, column=notes_col, value=notes_str or "-").style = "Attendance Data"
            for i in range(1, num_rows):
                ws.cell(row=current_row+i, column=notes_col, value="").style = "Attendance Data"

            for date_idx, d in enumerate(dates_list):
                col = date_idx + 8 # Date columns start after "Chỉ số" (Column 7)
                vals = _sheet1_values(emp_data[d], view_mode) if d in emp_data else ["-"] * num_rows
                for i, value in enumerate(vals):
                    ws.cell(row=current_row+i, column=col, value=value).style = "Attendance Data"
            current_row += num_rows

        jobs.checkpoint(job_id, "sheet2", 50)
        ws2 = wb.create_sheet(title="Thông tin chi tiết")
        # Added "Ngày vào làm" & Lunch Monitoring columns to Sheet 2
        ws2.append(_sheet2_headers())

        for cell in ws2[1]:
            cell.style = "Attendance Header"

        ws2_row = 2
        for idx, emp_id in enumerate(sorted_emp_ids):
            jobs.checkpoint(job_id)

            if idx % 10 == 0:
                jobs.checkpoint(job_id, progress=50 + int((idx / len(sorted_emp_ids)) * 25))

            emp_info = processed_data[emp_id]
            emp_m = emp_meta.get(emp_id)
            for d, ds in sorted(emp_info["days"].items()):
                ot = ds["ot"]
                display_ot = ot if (isinstance(ot, (int, float)) and ot > 0) else 0
                shift_code_val = ds.get("shift_code", ds.get("shift", "N"))
                full_id_val = emp_info.get("full_id") or "-"
                hired_date_val = emp_m.start_date.strftime("%d/%m/%Y") if emp_m and emp_m.start_date else "-"
                row_data = [
                    emp_id, full_id_val, emp_info["name"] or "-",
                    emp_info["department"] or "-",
                    emp_m.group_name if emp_m else "-",
                    hired_date_val,
                    d.strftime("%d/%m/%Y"),
                    ds["first"], ds["last"],
                    ds.get("lunch_out_str", "-"), ds.get("lunch_in_str", "-"),
                    ds.get("lunch_dur_str", "-"), ds.get("lunch_status_str", "-"),
                    ds.get("lunch_late_minutes", "-"),
                    ds["std"], display_ot, ds["late"], ds["early"],
                    shift_code_val,
                    ds.get("std_expected", 8.0),
                    ds.get("night_subsidy", 0),
                    # 9 cột phân loại theo shift_category + ca ngày/đêm
                    ds.get("work_normal", 0), ds.get("work_holiday", 0), ds.get("work_rotation", 0),
                    ds.get("ot_normal_day", 0), ds.get("ot_holiday_day", 0), ds.get("ot_rotation_day", 0),
                    ds.get("ot_normal_night", 0), ds.get("ot_holiday_night", 0), ds.get("ot_rotation_night", 0),
                    ds["note"],
                ]


                for c_idx, val in enumerate(row_data, 1):
                    ws2.cell(row=ws2_row, column=c_idx, value=val).style = "Attendance Data"

                ws2_row += 1

        jobs.checkpoint(job_id, "sheet3", 75)
        ws3_title = f"Bảng công {start_date.strftime('%d.%m')}-{end_date.strftime('%d.%m')}"
        ws3 = wb.create_sheet(title=ws3_title[:31]) # Excel sheet names are limited to 31 chars

        ws3_headers = [
            "Mã máy", "Mã công ty", "Tên nhân viên", "Phòng ban", "Nhóm", "Ngày vào làm",
            "Tổng Ngày Công",
            "Nghỉ Phép (P)", "Việc Riêng (R)", "Nghỉ Ốm (O)", "Nghỉ Tang (T)", "Nghỉ Cưới (C)", "Không Phép (K)",
            "Tổng số lần đi muộn", "Tổng số lần về sớm",
            "Tổng Giờ Công", "Tổng Tăng Ca", "Tổng Giờ trợ cấp ca đêm",
            "Tổng Giờ ngày thường", "Tổng Giờ ngày nghỉ lễ", "Tổng Giờ ngày nghỉ luân phiên",
            "Tổng TC thường - ca ngày", "Tổng TC lễ - ca ngày", "Tổng TC luân phiên - ca ngày",
            "Tổng TC thường - ca đêm", "Tổng TC lễ - ca đêm", "Tổng TC luân phiên - ca đêm"
        ]
        ws3.append(ws3_headers)
        for cell in ws3[1]:
            cell.style = "Attendance Header"

        for row_idx, emp_id in enumerate(sorted_emp_ids, start=2):
            jobs.checkpoint(job_id)
            emp_info = processed_data[emp_id]
            emp_m = emp_meta.get(emp_id)

            late_count = 0
            early_count = 0
            total_workdays = 0.0
            total_hp = total_hr = total_ho = total_ht = total_hc = total_hk = 0.0
            sum_std = sum_ot = sum_ns = 0.0
            sum_wn = sum_wh = sum_wr = 0.0
            sum_otnd = sum_othd = sum_otrd = 0.0
            sum_otnn = sum_othn = sum_otrn = 0.0

            for d in dates_list:
                if d not in emp_info["days"]: continue
                ds = emp_info["days"][d]

                # Calculate daily contributions: Actual Hours / Workday Base
                std_h = float(ds.get("std", 0.0))
                base = float(ds.get("workday_base", 8.0))
                if base > 0:
                    total_workdays += (std_h / base)
                    total_hp += (float(ds.get("hp", 0.0)) / base)
                    total_hr += (float(ds.get("hr", 0.0)) / base)
                    total_ho += (float(ds.get("ho", 0.0)) / base)
                    total_ht += (float(ds.get("ht", 0.0)) / base)
                    total_hc += (float(ds.get("hc", 0.0)) / base)
                    total_hk += (float(ds.get("hk", 0.0)) / base)

                if isinstance(ds.get("late"), (int, float)) and ds["late"] > 0: late_count += 1
                if isinstance(ds.get("early"), (int, float)) and ds["early"] > 0: early_count += 1

                sum_std += float(ds.get("std", 0.0))
                sum_ot  += float(ds.get("ot", 0.0))
                sum_ns  += float(ds.get("night_subsidy", 0.0))
                sum_wn  += float(ds.get("work_normal", 0.0))
                sum_wh  += float(ds.get("work_holiday", 0.0))
                sum_wr  += float(ds.get("work_rotation", 0.0))
                sum_otnd += float(ds.get("ot_normal_day", 0.0))
                sum_othd += float(ds.get("ot_holiday_day", 0.0))
                sum_otrd += float(ds.get("ot_rotation_day", 0.0))
                sum_otnn += float(ds.get("ot_normal_night", 0.0))
                sum_othn += float(ds.get("ot_holiday_night", 0.0))
                sum_otrn += float(ds.get("ot_rotation_night", 0.0))

            full_id_val = emp_info.get("full_id") or "-"
            hired_date_val = emp_m.start_date.strftime("%d/%m/%Y") if emp_m and emp_m.start_date else "-"

            row_data_ws3 = [
                emp_id, full_id_val, emp_info["name"] or "-",
                emp_info["department"] or "-",
                emp_m.group_name if emp_m else "-",
                hired_date_val,
                round(total_workdays, 3),
                round(total_hp, 3), round(total_hr, 3), round(total_ho, 3),
                round(total_ht, 3), round(total_hc, 3), round(total_hk, 3),
                late_count, early_count,
                round(sum_std, 2), round(sum_ot, 2), round(sum_ns, 2),
                round(sum_wn, 2), round(sum_wh, 2), round(sum_wr, 2),
                round(sum_otnd, 2), round(sum_othd, 2), round(sum_otrd, 2),
                round(sum_otnn, 2), round(sum_othn, 2), round(sum_otrn, 2)
            ]
            for col_idx, value in enumerate(row_data_ws3, start=1):
                ws3.cell(row=row_idx, column=col_idx, value=value).style = "Attendance Data"

        for sheet in [ws, ws2, ws3]:
            jobs.checkpoint(job_id, "formatting", 90)
            for col_idx in range(1, sheet.max_column + 1):
                column_letter = get_column_letter(col_idx)
                max_length = 0
                for row_idx in range(1, min(sheet.max_row, 20) + 1):
                    val = sheet.cell(row=row_idx, column=col_idx).value
                    if val:
                        length = max(len(line) for line in str(val).split('\n'))
                        if length > max_length: max_length = length

                adjusted_width = (max_length + 4) * 1.1
                sheet.column_dimensions[column_letter].width = min(adjusted_width, 60)

        jobs.checkpoint(job_id, "saving", 95)
        with tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx", prefix="Attendance_Export_Temp_") as tmp:
            result_path = Path(tmp.name)
        wb.save(result_path)
        jobs.checkpoint(job_id)
    except ExportCancelled:
        cancelled = True
    except Exception:
        logger.exception("Daily Summary export %s failed", job_id)
        error = "export_failed"
    finally:
        for resource in (wb, db):
            if resource is not None:
                try:
                    resource.close()
                except Exception:
                    logger.exception("Could not close export resource for %s", job_id)
                    error = "export_failed"
        if result_path is not None and (error or cancelled):
            jobs.discard(result_path)
            result_path = None
        published = jobs.finish(job_id, error=error, cancelled=cancelled, path=result_path)
        if result_path is not None and not published:
            jobs.discard(result_path)
