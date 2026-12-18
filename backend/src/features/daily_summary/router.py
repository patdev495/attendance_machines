import io
import logging
import anyio
from itertools import batched
from math import isfinite
from random import random
from time import perf_counter
from fastapi import APIRouter, Depends, Query, HTTPException, BackgroundTasks, UploadFile, File, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.encoders import jsonable_encoder
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy import func, desc
from starlette.concurrency import run_in_threadpool
from typing import Optional

from config import config
from database import get_db, AttendanceLog, EmployeeLocalRegistry, EmployeeMetadata, ShiftDefinition
from features.employees.registry_service import SOURCE_LOG_ONLY, employee_search_filter, normalize_employee_id
from features.employees.search import EmployeeSearchMode
from utils.date_utils import parse_date_robust

from .service import process_summary_rows, sync_employees_full, sync_status, status_lock
from .employee_verification import verify_report_employees
from .projection import load_stored_page, ready_revisions
from .export_service import run_export_task
from .export_jobs import ExportJobs, ExportError, get_export_jobs
from .schema import ExportMode
from .report_query import (
    build_daily_summary_query,
    build_log_work_date_subquery,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/daily-summary", tags=["Daily Summary"])

@router.get("/unique-shifts")
def get_unique_shifts(db: Session = Depends(get_db)):
    # Only pull from the official definitions table
    q = db.query(ShiftDefinition.shift_code).distinct()

    results = [r[0] for r in q.all()]
    unique_shifts = sorted(list(set(s.strip().upper() for s in results if s and s.strip())))

    return sorted(set(unique_shifts) | {"N", "D", "N12", "D12"})



@router.get("")
def get_daily_summary(
    background_tasks: BackgroundTasks,
    response: Response,
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    employee_id: Optional[str] = Query(None),
    machine_ip: Optional[str] = Query(None),
    shift: Optional[str] = Query(None),
    min_hours: Optional[float] = Query(None),
    max_hours: Optional[float] = Query(None),
    only_missing: Optional[bool] = Query(False),
    late_arrival: Optional[bool] = Query(False),
    early_departure: Optional[bool] = Query(False),
    department: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    search_mode: EmployeeSearchMode = EmployeeSearchMode.CONTAINS,
    db: Session = Depends(get_db)
):
    try:
        parsed_start = parse_date_robust(start_date)
        parsed_end = parse_date_robust(end_date)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    def payload(items, total):
        return {"items": items, "total_count": total, "total_pages": (total + size - 1) // size,
                "page": page, "size": size}

    bounded = parsed_start and parsed_end and parsed_start <= parsed_end
    if bounded:
        background_tasks.add_task(verify_report_employees, db.get_bind(), parsed_start, parsed_end, employee_id, search_mode)
    term = normalize_employee_id(employee_id)
    search_rollout = config.DAILY_SUMMARY_SEARCH_ROLLOUT if term else "on"
    base_mode = config.DAILY_SUMMARY_MODE
    shadow = "shadow" in (base_mode, search_rollout)
    can_read_stored = base_mode in {"on", "shadow"} and search_rollout in {"on", "shadow"}
    eligible = (
        bounded and (not term or search_mode in config.DAILY_SUMMARY_SEARCH_MODES)
        and all(value is None or isfinite(value) for value in (min_hours, max_hours))
    )
    comparison = None
    if eligible and can_read_stored and (not shadow or random() < config.DAILY_SUMMARY_SHADOW_SAMPLE):
        stored_started = perf_counter()
        try:
            revisions = ready_revisions(db, parsed_start, parsed_end) if shadow else None
            stored = load_stored_page(
                db, parsed_start, parsed_end, page=page, size=size, machine_ip=machine_ip,
                shift=shift, department=department, status=status, min_hours=min_hours, max_hours=max_hours,
                only_missing=only_missing, late_arrival=late_arrival, early_departure=early_departure,
                employee_search=term, search_mode=search_mode,
            ) if not shadow or revisions is not None else None
            if stored is not None:
                if not shadow:
                    response.headers["X-Daily-Summary-Source"] = "stored"
                    return payload(*stored)
                comparison = (stored, revisions, (perf_counter() - stored_started) * 1000)
            else:
                logger.debug("Daily Summary used live data: range not ready, search_mode=%s search_length=%s",
                             search_mode, len(term))
        except SQLAlchemyError:
            db.rollback()
            logger.exception("Stored Daily Summary query failed; using live data")
    response.headers["X-Daily-Summary-Source"] = "live"
    live_started = perf_counter()

    parts = build_daily_summary_query(
        db, parsed_start, parsed_end, employee_search=employee_id, search_mode=search_mode,
    )
    query = parts.query
    summary_days = parts.summary_days

    # 5. Filters
    if machine_ip: query = query.filter(summary_days.c.machine_ip == machine_ip)

    if department:
        query = query.filter(func.coalesce(EmployeeLocalRegistry.department, EmployeeMetadata.department) == department)

    if status and status != 'All':
        # Match against our dynamic status logic
        dynamic_status = func.coalesce(EmployeeLocalRegistry.source_status, SOURCE_LOG_ONLY)
        query = query.filter(dynamic_status == status)

    if shift:
        query = query.filter(parts.effective_shift == shift)

    query = query.order_by(desc(summary_days.c.work_date), summary_days.c.employee_id)

    rules_pool = db.query(ShiftDefinition).all()


    if min_hours or max_hours or only_missing or late_arrival or early_departure:
        # These filters depend on the work calculation. Keep counting after
        # collecting the requested page, then load lunch data for that page.
        if min_hours and min_hours > 0:
            query = query.filter(summary_days.c.tap_count > 0)
        page_start = (page - 1) * size
        page_rows = []
        total = 0
        for batch in batched(query.yield_per(256), 256):
            items = process_summary_rows(batch, rules_pool=rules_pool, include_lunch=False)
            for row, item in zip(batch, items):
                if only_missing and not (item['tap_count'] < 2 or item['note']):
                    continue
                work_hours = item['work_hours'] or 0.0
                if min_hours and work_hours < min_hours:
                    continue
                if max_hours and work_hours > max_hours:
                    continue
                if late_arrival and not item['minutes_late'] > 0:
                    continue
                if early_departure and not item['minutes_early_leave'] > 0:
                    continue
                if page_start <= total < page_start + size:
                    page_rows.append(row)
                total += 1
        summary_items = process_summary_rows(page_rows, rules_pool=rules_pool, db=db)
    else:
        # Standard case: get the page and total in one database query.  Calling
        # query.count() first repeats the expensive Raw Log aggregation.
        paged_query = query.add_columns(func.count().over().label("total_count"))
        results = paged_query.offset((page - 1) * size).limit(size).all()
        # A window count is unavailable when a caller requests a page beyond
        # the result set. Preserve the previous API contract for that edge.
        total = results[0].total_count if results else query.count()
        summary_items = process_summary_rows(results, rules_pool=rules_pool, db=db)


    if comparison is not None:
        stored, revisions, stored_ms = comparison
        try:
            if ready_revisions(db, parsed_start, parsed_end) == revisions:
                matches = stored == (summary_items, total)
                response.headers["X-Daily-Summary-Comparison"] = "match" if matches else "mismatch"
                logger.log(logging.INFO if matches else logging.WARNING,
                           "Daily Summary comparison match=%s stored_ms=%.1f live_ms=%.1f search_mode=%s search_length=%s",
                           matches, stored_ms, (perf_counter() - live_started) * 1000, search_mode, len(term))
        except SQLAlchemyError:
            logger.exception("Could not validate the Daily Summary comparison")
    return payload(summary_items, total)

@router.get("/detail")
def get_daily_detail(
    employee_id: str = Query(...),
    work_date: str = Query(...),
    exact_employee: bool = False,
    db: Session = Depends(get_db)
):
    try:
        parsed_work_date = parse_date_robust(work_date)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    base_calc_sub = build_log_work_date_subquery(
        db,
        start_date=parsed_work_date,
        end_date=parsed_work_date,
        date_padding_days=1,
    )

    row_employee_id = base_calc_sub.c.employee_id
    employee_filter = (
        row_employee_id == employee_id if exact_employee else employee_search_filter(db, employee_id, row_employee_id)
    )
    logs = db.query(AttendanceLog) \
             .join(base_calc_sub, AttendanceLog.id == base_calc_sub.c.id) \
             .filter(employee_filter) \
             .filter(base_calc_sub.c.work_date == parsed_work_date) \
             .order_by(AttendanceLog.attendance_time) \
             .all()
    return logs

@router.post("/export")
def start_export(
    background_tasks: BackgroundTasks,
    start_date: str = Query(...),
    end_date: str = Query(...),
    view_mode: ExportMode = Query(...),
    db: Session = Depends(get_db),
    jobs: ExportJobs = Depends(get_export_jobs),
):
    try:
        parsed_start = parse_date_robust(start_date)
        parsed_end = parse_date_robust(end_date)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if parsed_start is None or parsed_end is None or parsed_start > parsed_end:
        raise HTTPException(status_code=400, detail="A valid start date and end date are required.")

    try:
        accepted = jobs.reserve(parsed_start, parsed_end, view_mode)
    except ExportError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code})
    background_tasks.add_task(run_export_task, parsed_start, parsed_end, view_mode, jobs, accepted["job_id"])
    background_tasks.add_task(verify_report_employees, db.get_bind(), parsed_start, parsed_end)
    return ExportStartResponse(jsonable_encoder(accepted), background=background_tasks)


class ExportStartResponse(JSONResponse):
    """An admitted export remains owned even if its HTTP response is lost."""

    async def __call__(self, scope, receive, send):
        background = self.background
        self.background = None
        try:
            await super().__call__(scope, receive, send)
        finally:
            if background is not None:
                with anyio.CancelScope(shield=True):
                    await background()

@router.get("/export/status")
def get_export_status(job_id: str = Query(...), jobs: ExportJobs = Depends(get_export_jobs)):
    try:
        return jobs.status(job_id)
    except ExportError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code})

@router.get("/export/download")
def download_export(job_id: str = Query(...), jobs: ExportJobs = Depends(get_export_jobs)):
    try:
        job = jobs.status(job_id)
        filepath = jobs.claim_download(job_id)
    except ExportError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code})
    download_name = f"Attendance_{job['start_date']:%Y%m%d}_{job['end_date']:%Y%m%d}.xlsx"
    headers = {
        "Content-Disposition": f'inline; filename="{download_name}"',
        "Access-Control-Expose-Headers": "Content-Disposition",
        "Cache-Control": "no-store",
    }
    return ExportFileResponse(
        filepath,
        jobs=jobs, job_id=job_id,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=headers,
    )


class ExportFileResponse(FileResponse):
    """A claimed result is consumed even when its HTTP transfer is interrupted."""

    def __init__(self, *args, jobs, job_id, **kwargs):
        super().__init__(*args, **kwargs)
        self.jobs = jobs
        self.job_id = job_id

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(self.jobs.consume, self.job_id)

@router.post("/export/cancel")
def cancel_export(job_id: str = Query(...), jobs: ExportJobs = Depends(get_export_jobs)):
    try:
        return jobs.cancel(job_id)
    except ExportError as exc:
        detail = {"code": exc.code}
        if exc.state is not None:
            detail["state"] = exc.state
        raise HTTPException(status_code=exc.status_code, detail=detail)

@router.post("/sync-excel")
async def sync_excel(background_tasks: BackgroundTasks, file: Optional[UploadFile] = File(None)):
    content = None
    if file:
        file_content = await file.read()
        content = io.BytesIO(file_content)
    background_tasks.add_task(sync_employees_full, content)
    return {"status": "Started"}

@router.get("/sync-excel/status")
def get_sync_excel_status():
    with status_lock:
        return sync_status
