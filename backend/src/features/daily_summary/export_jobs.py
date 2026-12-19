"""Ownership of Daily Summary export attempts within one application process."""

from threading import Lock
from uuid import uuid4
from pathlib import Path
import time
import logging
import asyncio
from contextlib import asynccontextmanager, suppress

logger = logging.getLogger(__name__)
RESULT_TTL_SECONDS = 30 * 60


class ExportError(Exception):
    def __init__(self, code: str, status_code: int, state: str | None = None):
        super().__init__(code)
        self.code = code
        self.status_code = status_code
        self.state = state


class ExportCancelled(Exception):
    pass


class ExportJobs:
    def __init__(self):
        self._lock = Lock()
        self._jobs = {}
        self._active = None
        self._files = {}
        self._finished = {}
        self._garbage = set()

    def reserve(self, start_date, end_date, view_mode):
        self.sweep()
        with self._lock:
            if self._active is not None:
                raise ExportError("export_busy", 409)
            job_id = uuid4().hex
            self._jobs[job_id] = {
                "job_id": job_id, "start_date": start_date, "end_date": end_date,
                "view_mode": view_mode, "state": "accepted", "progress": 0,
                "current_step": "fetching", "error": None,
            }
            self._active = job_id
            return dict(self._jobs[job_id])

    def status(self, job_id):
        self.sweep()
        with self._lock:
            if job_id not in self._jobs:
                raise ExportError("export_not_found", 404)
            return dict(self._jobs[job_id])

    def checkpoint(self, job_id, step=None, progress=None):
        with self._lock:
            job = self._jobs[job_id]
            if job["state"] == "cancelling":
                raise ExportCancelled()
            job["state"] = "running"
            if step is not None:
                job["current_step"] = step
            if progress is not None:
                job["progress"] = min(progress, 99)

    def cancel(self, job_id):
        self.sweep()
        with self._lock:
            if job_id not in self._jobs:
                raise ExportError("export_not_found", 404)
            job = self._jobs[job_id]
            if job["state"] not in {"accepted", "running", "cancelling", "cancelled"}:
                raise ExportError("export_not_cancellable", 409, state=job["state"])
            if job["state"] != "cancelled":
                job["state"] = "cancelling"
            return dict(job)

    def finish(self, job_id, error=None, path=None, cancelled=False):
        with self._lock:
            cancelled = cancelled or self._jobs[job_id]["state"] == "cancelling" and error is None
            if path is None or not (cancelled or error):
                return self._finish_locked(job_id, error, cancelled, path)

        # Cancellation can arrive during worker cleanup. Keep the slot reserved
        # while removing the file, without holding the lock during filesystem I/O.
        self.discard(path)
        with self._lock:
            return self._finish_locked(job_id, error, cancelled, None)

    def _finish_locked(self, job_id, error, cancelled, path):
        self._jobs[job_id].update(
            state="failed" if error else "cancelled" if cancelled else "ready",
            progress=0 if error or cancelled else 100, error=error,
        )
        if self._active == job_id:
            self._active = None
        self._finished[job_id] = time.monotonic()
        if path is not None:
            self._files[job_id] = Path(path)
        return path is not None

    def claim_download(self, job_id):
        self.sweep()
        with self._lock:
            if job_id not in self._jobs:
                raise ExportError("export_not_found", 404)
            state = self._jobs[job_id]["state"]
            if state in {"consumed", "expired"}:
                raise ExportError("export_unavailable", 410)
            if state != "ready":
                raise ExportError("export_not_ready", 409)
            if not self._files[job_id].is_file():
                self._files.pop(job_id)
                self._jobs[job_id]["state"] = "expired"
                self._finished[job_id] = time.monotonic()
                raise ExportError("export_unavailable", 410)
            self._jobs[job_id]["state"] = "downloading"
            return self._files[job_id]

    def consume(self, job_id):
        with self._lock:
            self._jobs[job_id]["state"] = "consumed"
            path = self._files.pop(job_id, None)
            self._finished[job_id] = time.monotonic()
        if path is not None:
            self.discard(path)

    def discard(self, path):
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not remove an export artifact; cleanup will retry", exc_info=True)
            with self._lock:
                self._garbage.add(Path(path))

    def sweep(self):
        now = time.monotonic()
        with self._lock:
            paths = list(self._garbage)
            self._garbage.clear()
            for job_id, finished in list(self._finished.items()):
                job = self._jobs[job_id]
                if now - finished < RESULT_TTL_SECONDS or job["state"] == "downloading":
                    continue
                if job["state"] == "ready":
                    job["state"] = "expired"
                    path = self._files.pop(job_id, None)
                    if path is not None:
                        paths.append(path)
                    self._finished[job_id] = now
                else:
                    del self._jobs[job_id]
                    del self._finished[job_id]
        for path in paths:
            self.discard(path)

    def close(self):
        with self._lock:
            paths = [*self._files.values(), *self._garbage]
            self._files.clear()
            self._garbage.clear()
            self._jobs.clear()
            self._finished.clear()
            self._active = None
        for path in paths:
            self.discard(path)


export_jobs = ExportJobs()


def get_export_jobs():
    return export_jobs


@asynccontextmanager
async def export_job_lifespan():
    async def cleanup():
        while True:
            await asyncio.sleep(60)
            await asyncio.to_thread(export_jobs.sweep)

    task = asyncio.create_task(cleanup())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        await asyncio.to_thread(export_jobs.close)
