import os
import sqlite3
import subprocess
import sys
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "apply_indexes.py"


def test_index_cli_reports_missing_indexes_then_can_apply_twice(tmp_path):
    database = tmp_path / "old-demo.db"
    with sqlite3.connect(database) as db:
        db.executescript("""
            CREATE TABLE AttendanceLogs (
                id INTEGER PRIMARY KEY, attendance_time DATETIME, attendance_date DATE,
                employee_id TEXT, machine_ip TEXT
            );
            CREATE TABLE EmployeeDailyShifts (
                employee_id TEXT, work_date DATE, shift_code TEXT,
                PRIMARY KEY (employee_id, work_date)
            );
        """)

    def run(command, *options):
        return subprocess.run(
            [sys.executable, str(SCRIPT), command, "--sqlite", str(database), *options],
            capture_output=True, text=True, timeout=20,
            env={**os.environ, "DEMO_MODE": "false", "DB_SERVER": "127.0.0.1,1"},
        )

    before = run("check")
    assert before.returncode == 1, before.stderr
    assert "missing AttendanceLogs(attendance_time, id)" in before.stdout
    first = run("apply", "--only", "idx_logs_time_id")
    assert first.returncode == 0, first.stdout + first.stderr
    after_first = run("check")
    assert "ready AttendanceLogs(attendance_time, id)" in after_first.stdout
    assert "missing EmployeeDailyShifts(work_date, employee_id)" in after_first.stdout
    assert run("apply").returncode == 0
    assert run("apply").returncode == 0
    after = run("check")
    assert after.returncode == 0, after.stdout + after.stderr
    assert "ready AttendanceLogs(attendance_time, id)" in after.stdout
