import pytest
import sys
import os
import tempfile
from pathlib import Path
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))

# The app modules use absolute imports from backend/src, while tests import
# package paths such as backend.src.database.
for path in (ROOT_DIR, SRC_DIR):
    if path not in sys.path:
        sys.path.append(path)

# Configure disposable resources before importing database or the application.
# DEMO_MODE alone would still open the tracked demo_data/attendance.db.
_runtime = tempfile.TemporaryDirectory(prefix="attendance-tests-")
_runtime_path = Path(_runtime.name)
import config as test_config

test_config.DEMO_MODE = False
test_config.Config.DATABASE_URL = property(lambda self: f"sqlite:///{_runtime_path / 'startup.db'}")
test_config.Config.MEAL_DATABASE_URL = property(lambda self: f"sqlite:///{_runtime_path / 'meal.db'}")
test_config.config.STATIC_DIR = _runtime_path / "static"
test_config.config.AUDIO_DIR = _runtime_path / "audio"
test_config.config.MACHINES_FILE = _runtime_path / "machines.txt"
test_config.config.MACHINES_FILE.write_text("", encoding="utf-8")

import database
sys.modules["backend.src.database"] = database
from database import Base, get_db
from backend.src.main import app

# Use in-memory SQLite for tests to keep them fast and independent of MSSQL
SQLALCHEMY_DATABASE_URL = "sqlite:///:memory:"

engine = create_engine(
    SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False}
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def pytest_sessionfinish(session, exitstatus):
    engine.dispose()
    database.engine.dispose()
    database.meal_engine.dispose()
    _runtime.cleanup()

@pytest.fixture(scope="session")
def db_engine():
    """Create all tables in the in-memory database."""
    Base.metadata.create_all(bind=engine)
    yield engine
    Base.metadata.drop_all(bind=engine)

@pytest.fixture(scope="function")
def db_session(db_engine, monkeypatch):
    """Provide a clean database session for each test function."""
    connection = db_engine.connect()
    transaction = connection.begin()
    session = TestingSessionLocal(bind=connection)

    # Legacy Shift Definition reads must use the same test DB as fixture data.
    from backend.src.utils import shift_utils
    monkeypatch.setattr(shift_utils, "SessionLocal", sessionmaker(bind=connection))
    
    yield session
    
    session.close()
    transaction.rollback()
    connection.close()

@pytest.fixture(scope="function")
def client(db_session, monkeypatch):
    from features.daily_summary.export_jobs import ExportJobs, get_export_jobs
    jobs = ExportJobs()
    app.dependency_overrides[get_export_jobs] = lambda: jobs
    from features.machines.live_monitor import live_monitor
    monkeypatch.setattr(live_monitor, "start", lambda: None)
    monkeypatch.setattr(live_monitor, "stop", lambda: None)
    """Provide a TestClient for FastAPI with the overridden database dependency."""
    def override_get_db():
        try:
            yield db_session
        finally:
            pass
    
    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
    jobs.close()
