"""Exercise the export contract through HTTP with real SQLite and XLSX files."""

import asyncio
import json
import time
from io import BytesIO
from threading import Event
from pathlib import Path

import httpx
import pytest
from openpyxl import load_workbook
from openpyxl.workbook.workbook import Workbook
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from database import Base, get_db
from features.daily_summary import export_service
from features.daily_summary.router import router
from features.daily_summary.export_jobs import ExportJobs, get_export_jobs


PERIOD = {"start_date": "2026-11-25", "end_date": "2026-11-25", "view_mode": "both"}


@pytest.fixture
def export_app(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'export.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr(export_service, "SessionLocal", sessions)
    app = FastAPI()
    app.include_router(router)
    jobs = ExportJobs()
    app.dependency_overrides[get_export_jobs] = lambda: jobs

    def db_dependency():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = db_dependency
    yield app
    jobs.close()
    engine.dispose()


class ResponseGate:
    """Pause after HTTP has sent its first start response, before background work."""

    def __init__(self, app, path="/api/daily-summary/export", method="POST"):
        self.app = app
        self.path = path
        self.method = method
        self.sent = asyncio.Event()
        self.release = asyncio.Event()
        self.first = True
        self.response = None

    async def __call__(self, scope, receive, send):
        gated = self.first and scope["path"] == self.path and scope["method"] == self.method
        if gated:
            self.first = False

        async def gated_send(message):
            await send(message)
            if gated and message["type"] == "http.response.body" and not message.get("more_body"):
                if self.method == "POST":
                    self.response = json.loads(message["body"])
                self.sent.set()
                await asyncio.wait_for(self.release.wait(), 10)

        await self.app(scope, receive, gated_send)


def test_export_reserves_its_place_before_background_work_starts(export_app):
    async def scenario():
        gate = ResponseGate(export_app)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gate), base_url="http://test") as client:
            first = asyncio.create_task(client.post("/api/daily-summary/export", params=PERIOD))
            try:
                await asyncio.wait_for(gate.sent.wait(), 10)
                second = await client.post("/api/daily-summary/export", params=PERIOD)
                assert second.status_code == 409
            finally:
                gate.release.set()
                await first

    asyncio.run(scenario())


def test_export_status_stays_with_its_original_period_after_another_export(export_app):
    with TestClient(export_app) as client:
        first = client.post("/api/daily-summary/export", params=PERIOD).json()
        second = client.post("/api/daily-summary/export", params={**PERIOD, "start_date": "2026-11-26", "end_date": "2026-11-26"}).json()
        state = client.get("/api/daily-summary/export/status", params={"job_id": first["job_id"]}).json()
        assert state["job_id"] != second["job_id"]
        assert state["start_date"] == "2026-11-25"
        assert state["state"] == "ready"


def test_invalid_export_mode_does_not_reserve_the_export_slot(export_app):
    with TestClient(export_app) as client:
        invalid = client.post("/api/daily-summary/export", params={**PERIOD, "view_mode": "unknown"})
        assert invalid.status_code == 422
        assert client.post("/api/daily-summary/export", params=PERIOD).status_code == 200


def test_export_can_be_downloaded_once_by_its_job_id(export_app):
    with TestClient(export_app) as client:
        job = client.post("/api/daily-summary/export", params=PERIOD).json()
        params = {"job_id": job["job_id"]}
        download = client.get("/api/daily-summary/export/download", params=params)
        assert download.status_code == 200
        assert download.headers["cache-control"] == "no-store"
        with BytesIO(download.content) as content:
            workbook = load_workbook(content, read_only=True)
            assert workbook.sheetnames == ["Attendance Export", "Thông tin chi tiết", "Bảng công 25.11-25.11"]
            workbook.close()
        assert client.get("/api/daily-summary/export/download", params=params).status_code == 410
        assert client.get("/api/daily-summary/export/status", params=params).json()["state"] == "consumed"


def test_cancellation_before_worker_start_is_preserved_until_it_stops(export_app):
    async def scenario():
        gate = ResponseGate(export_app)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gate), base_url="http://test") as client:
            first = asyncio.create_task(client.post("/api/daily-summary/export", params=PERIOD))
            try:
                await asyncio.wait_for(gate.sent.wait(), 10)
                params = {"job_id": gate.response["job_id"]}
                cancel = await client.post("/api/daily-summary/export/cancel", params=params)
                assert cancel.json()["state"] == "cancelling"
                assert (await client.post("/api/daily-summary/export", params=PERIOD)).status_code == 409
            finally:
                gate.release.set()
                await first
            state = (await client.get("/api/daily-summary/export/status", params=params)).json()
            assert state["state"] == "cancelled"
            assert (await client.get("/api/daily-summary/export/download", params=params)).status_code == 409
            assert (await client.post("/api/daily-summary/export", params=PERIOD)).status_code == 200

    asyncio.run(scenario())


def test_cancellation_while_saving_waits_for_io_and_never_publishes_a_file(export_app, monkeypatch):
    entered = Event()
    release = Event()
    save = Workbook.save

    def held_save(workbook, path):
        entered.set()
        assert release.wait(10)
        return save(workbook, path)

    monkeypatch.setattr(Workbook, "save", held_save)

    async def scenario():
        gate = ResponseGate(export_app)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gate), base_url="http://test") as client:
            first = asyncio.create_task(client.post("/api/daily-summary/export", params=PERIOD))
            try:
                await asyncio.wait_for(gate.sent.wait(), 10)
                params = {"job_id": gate.response["job_id"]}
                gate.release.set()
                assert await asyncio.to_thread(entered.wait, 10)
                await client.post("/api/daily-summary/export/cancel", params=params)
                state = (await client.get("/api/daily-summary/export/status", params=params)).json()
                assert state["state"] == "cancelling"
                assert (await client.post("/api/daily-summary/export", params=PERIOD)).status_code == 409
            finally:
                gate.release.set()
                release.set()
                await first
            assert (await client.get("/api/daily-summary/export/status", params=params)).json()["state"] == "cancelled"
            assert (await client.get("/api/daily-summary/export/download", params=params)).status_code == 409

    asyncio.run(scenario())


def test_database_connection_failure_does_not_leave_the_export_slot_busy(export_app, monkeypatch):
    sessions = export_service.SessionLocal

    def unavailable():
        raise OSError("private connection details")

    monkeypatch.setattr(export_service, "SessionLocal", unavailable)
    with TestClient(export_app) as client:
        job = client.post("/api/daily-summary/export", params=PERIOD).json()
        state = client.get("/api/daily-summary/export/status", params={"job_id": job["job_id"]}).json()
        assert state["state"] == "failed"
        assert state["error"] == "export_failed"
        monkeypatch.setattr(export_service, "SessionLocal", sessions)
        assert client.post("/api/daily-summary/export", params=PERIOD).status_code == 200


def test_unclaimed_export_expires_without_serving_another_result(export_app, monkeypatch):
    with TestClient(export_app) as client:
        job = client.post("/api/daily-summary/export", params=PERIOD).json()
        params = {"job_id": job["job_id"]}
        monotonic = time.monotonic
        monkeypatch.setattr(time, "monotonic", lambda: monotonic() + 1801)
        assert client.get("/api/daily-summary/export/download", params=params).status_code == 410
        assert client.get("/api/daily-summary/export/status", params=params).json()["state"] == "expired"


def test_a_missing_result_is_reported_unavailable_instead_of_a_transfer_error(export_app, monkeypatch):
    save = Workbook.save

    def disappearing_file(workbook, path):
        save(workbook, path)
        Path(path).unlink()

    monkeypatch.setattr(Workbook, "save", disappearing_file)
    with TestClient(export_app) as client:
        job = client.post("/api/daily-summary/export", params=PERIOD).json()
        result = client.get("/api/daily-summary/export/download", params={"job_id": job["job_id"]})
        assert result.status_code == 410


def test_database_cleanup_failure_finishes_the_attempt_and_releases_its_slot(export_app, monkeypatch):
    sessions = export_service.SessionLocal

    def failing_close():
        db = sessions()
        close = db.close

        def close_then_fail():
            close()
            raise OSError("connection cleanup failed")

        db.close = close_then_fail
        return db

    monkeypatch.setattr(export_service, "SessionLocal", failing_close)
    with TestClient(export_app) as client:
        job = client.post("/api/daily-summary/export", params=PERIOD).json()
        state = client.get("/api/daily-summary/export/status", params={"job_id": job["job_id"]}).json()
        assert state["state"] == "failed"
        monkeypatch.setattr(export_service, "SessionLocal", sessions)
        assert client.post("/api/daily-summary/export", params=PERIOD).status_code == 200


def test_two_downloads_cannot_claim_the_same_result(export_app):
    async def scenario():
        gate = ResponseGate(export_app, "/api/daily-summary/export/download", "GET")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gate), base_url="http://test") as client:
            job = (await client.post("/api/daily-summary/export", params=PERIOD)).json()
            params = {"job_id": job["job_id"]}
            first = asyncio.create_task(client.get("/api/daily-summary/export/download", params=params))
            try:
                await asyncio.wait_for(gate.sent.wait(), 10)
                assert (await client.get("/api/daily-summary/export/download", params=params)).status_code == 409
            finally:
                gate.release.set()
                response = await first
            assert response.status_code == 200
            assert (await client.get("/api/daily-summary/export/download", params=params)).status_code == 410

    asyncio.run(scenario())


def test_starting_a_new_export_does_not_replace_a_ready_workbook(export_app):
    with TestClient(export_app) as client:
        first = client.post("/api/daily-summary/export", params=PERIOD).json()
        second = client.post("/api/daily-summary/export", params={**PERIOD, "end_date": "2026-11-26"}).json()
        for job, title in ((first, "Bảng công 25.11-25.11"), (second, "Bảng công 25.11-26.11")):
            download = client.get("/api/daily-summary/export/download", params={"job_id": job["job_id"]})
            with BytesIO(download.content) as content:
                workbook = load_workbook(content, read_only=True)
                assert workbook.sheetnames[2] == title
                workbook.close()


@pytest.mark.parametrize("path,method", [("status", "get"), ("download", "get"), ("cancel", "post")])
def test_export_operations_require_an_explicit_known_job(export_app, path, method):
    with TestClient(export_app) as client:
        request = getattr(client, method)
        assert request(f"/api/daily-summary/export/{path}").status_code == 422
        assert request(f"/api/daily-summary/export/{path}", params={"job_id": "unknown"}).status_code == 404


def test_cancellation_after_a_query_stops_before_using_the_connection_again(export_app, monkeypatch):
    entered = Event()
    release = Event()
    execute = Session.execute

    def interrupted_connection(db, *args, **kwargs):
        if entered.is_set():
            raise OSError("The connection became unavailable after the first query")
        result = execute(db, *args, **kwargs)
        entered.set()
        assert release.wait(10)
        return result

    monkeypatch.setattr(Session, "execute", interrupted_connection)

    async def scenario():
        gate = ResponseGate(export_app)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gate), base_url="http://test") as client:
            first = asyncio.create_task(client.post("/api/daily-summary/export", params=PERIOD))
            try:
                await asyncio.wait_for(gate.sent.wait(), 10)
                params = {"job_id": gate.response["job_id"]}
                gate.release.set()
                assert await asyncio.to_thread(entered.wait, 10)
                await client.post("/api/daily-summary/export/cancel", params=params)
            finally:
                gate.release.set()
                release.set()
                await first
            assert (await client.get("/api/daily-summary/export/status", params=params)).json()["state"] == "cancelled"

    asyncio.run(scenario())


def test_cancelling_a_finished_export_returns_its_current_state(export_app):
    with TestClient(export_app) as client:
        job = client.post("/api/daily-summary/export", params=PERIOD).json()
        response = client.post("/api/daily-summary/export/cancel", params={"job_id": job["job_id"]})
        assert response.status_code == 409
        assert response.json()["detail"]["state"] == "ready"


def test_download_name_identifies_the_requested_period(export_app):
    with TestClient(export_app) as client:
        job = client.post("/api/daily-summary/export", params=PERIOD).json()
        response = client.get("/api/daily-summary/export/download", params={"job_id": job["job_id"]})
        assert 'filename="Attendance_20261125_20261125.xlsx"' in response.headers["content-disposition"]


def test_lost_start_response_does_not_leave_an_accepted_attempt_busy_forever(export_app):
    async def scenario():
        drop_next = True

        async def interrupted_wire(scope, receive, send):
            nonlocal drop_next
            drop = drop_next and scope["path"] == "/api/daily-summary/export"
            if drop:
                drop_next = False

            async def send_response(message):
                if drop and message["type"] == "http.response.body":
                    raise ConnectionError("HTTP client disconnected before receiving the start response")
                await send(message)

            await export_app(scope, receive, send_response)

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=interrupted_wire), base_url="http://test") as client:
            with pytest.raises(ConnectionError):
                await client.post("/api/daily-summary/export", params=PERIOD)
            response = await client.post("/api/daily-summary/export", params=PERIOD)
            assert response.status_code == 200

    asyncio.run(scenario())
