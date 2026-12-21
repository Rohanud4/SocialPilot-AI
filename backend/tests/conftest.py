import os
import tempfile
from pathlib import Path

tmp = tempfile.TemporaryDirectory()
os.environ.update(
    DATABASE_URL="sqlite:///" + str(Path(tmp.name) / "test.db"),
    DEMO_MODE="true",
    PILOT_TESTING="1",
    AI_PROVIDER="rules",
    SAMPLE_DATA="false",
    ADMIN_PASSWORD="",
    EMPLOYEE_PASSWORD="employee-test",
)

os.environ["MEDIA_ROOT"] = tmp.name
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models import Base, engine
from app.routes.api import attempts
from app.services.security import seed


@pytest.fixture(scope="session", autouse=True)
def release_database():
    yield
    engine.dispose()
    tmp.cleanup()


@pytest.fixture(autouse=True)
def setup():
    if (
        engine.url.get_backend_name() != "sqlite"
        or Path(engine.url.database).resolve() != Path(tmp.name).resolve() / "test.db"
    ):
        raise RuntimeError("Test engine is not isolated")
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    attempts.clear()
    seed()


@pytest.fixture
def client():
    c = TestClient(app)
    assert c.post("/auth/login", json={}).status_code == 200
    return c
