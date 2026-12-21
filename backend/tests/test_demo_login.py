from fastapi.testclient import TestClient

from app.main import app
from app.services.security import seed


def test_protect_existing_demo(client, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "demo-test-password")
    seed()
    assert client.get("/auth/me").status_code == 401
    browser = TestClient(app)
    empty = browser.post("/auth/login", json={})
    assert empty.status_code == 401
    assert "Sign in" in empty.text
    assert browser.post("/auth/login", json={"password": "wrong"}).status_code == 401
    assert browser.post("/auth/login", json={"password": "demo-test-password"}).status_code == 200
    seed()
    assert browser.get("/auth/me").status_code == 200
