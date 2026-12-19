"""Disposable application for browser tests; never uses deployment databases/hardware."""

import os
from pathlib import Path
import sys
import threading
from contextlib import asynccontextmanager
from datetime import date, datetime

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))
runtime = Path(os.environ["ATTENDANCE_E2E_DIR"])
runtime.mkdir(parents=True, exist_ok=True)

import config

config.DEMO_MODE = False
config.Config.DATABASE_URL = property(lambda self: f"sqlite:///{runtime / 'attendance.db'}")
config.Config.MEAL_DATABASE_URL = property(lambda self: f"sqlite:///{runtime / 'meal.db'}")
config.config.STATIC_DIR = runtime / "static"
config.config.AUDIO_DIR = runtime / "audio"
config.config.MACHINES_FILE = runtime / "machines.txt"
config.config.MACHINES_FILE.write_text("", encoding="utf-8")

from sqlalchemy.orm import Session
from database import engine, EmployeeLocalRegistry, AttendanceLog
from features.daily_summary import export_workbook
from main import app


@app.middleware("http")
async def identify_isolated_server(request, call_next):
    response = await call_next(request)
    response.headers["X-Attendance-Test-Run"] = runtime.name
    return response


# Control only external workbook I/O, without test-only production endpoints.
save = export_workbook.save_workbook


def controlled_save(workbook, path):
    for _ in range(2400):
        if not (runtime / "hold-save").exists():
            return save(workbook, path)
        threading.Event().wait(0.025)
    raise TimeoutError("Browser test did not release workbook I/O")


export_workbook.save_workbook = controlled_save


@asynccontextmanager
async def isolated_lifespan(_):
    from features.daily_summary.export_jobs import export_job_lifespan
    async with export_job_lifespan():
        yield


app.router.lifespan_context = isolated_lifespan

with Session(engine) as db:
    if db.get(EmployeeLocalRegistry, "EXPORT-E2E") is None:
        db.add(EmployeeLocalRegistry(employee_id="EXPORT-E2E", emp_name="Export Example", source_status="excel_synced"))
        db.add_all(AttendanceLog(
            employee_id="EXPORT-E2E", attendance_date=date(2026, 11, 25),
            attendance_time=datetime(2026, 11, 25, hour), machine_ip="192.0.2.1",
        ) for hour in (8, 17))
        db.commit()

if __name__ == "__main__":
    import uvicorn
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8019, log_level="warning"))

    def shutdown_commands():
        for line in sys.stdin:
            if line.strip() == "stop":
                server.should_exit = True
                break

    threading.Thread(target=shutdown_commands, daemon=True).start()
    server.run()
