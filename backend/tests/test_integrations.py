import httpx
import pytest
from fastapi.testclient import TestClient

from app.integrations import social
from app.main import app, frontend_origins
from app.models import (
    Account,
    Comment,
    Customer,
    Media,
    Notice,
    Post,
    Publication,
    Session,
)
from app.webhooks.meta import ingest
from app.workers.jobs import tick
from tests.test_pilot import dm, event


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "[::1]"])
@pytest.mark.parametrize("port", [3000, 3001])
def test_local_demo_login(host, port):
    browser = TestClient(app)
    origin = f"http://{host}:{port}"
    result = browser.post("/auth/login", headers={"Origin": origin}, json={})
    assert result.status_code == 200
    assert result.headers["access-control-allow-origin"] == origin
    assert browser.get("/workspace").json()["admin"]


def test_live_dashboard_origin():
    base = "http://localhost:3000"
    extra = "http://127.0.0.1:3001"
    assert frontend_origins(base, False) == {base}
    assert frontend_origins(base, False, extra) == {base, extra, "http://127.0.0.1:3000"}
    for other in ("*", "http://127.0.0.1:3002", "https://evil.example"):
        assert frontend_origins(base, False, other) == {base}
    public = "https://dashboard.example"
    assert frontend_origins(public, False, extra) == {public}


def test_demo_origin_boundary():
    for origin in ("https://example.com", "http://localhost:4000", "null"):
        response = TestClient(app).post(
            "/auth/login", headers={"Origin": origin}, json={}
        )
        assert response.status_code == 403
    assert frontend_origins("https://dashboard.example/", False) == {
        "https://dashboard.example"
    }


def test_preview_and_mask():
    event()
    r = dm()
    assert r["lead"] in r["preview"] and "202555" not in r["preview"]


def test_denied_consent_during_takeover(client):
    event()
    dm()
    client.post("/threads/1", json={"action": "Take over"}).raise_for_status()
    dm("Stop", consent="unknown")
    with Session() as db:
        assert not db.get(Customer, 1).phone and db.get(Customer, 1).consent == "no"


def test_graph_failure(monkeypatch):
    def request(*a, **kw):
        return httpx.Response(
            403, json={"error": {"code": 200, "message": "missing permission"}}
        )

    monkeypatch.setattr(httpx, "request", request)
    import pytest

    with pytest.raises(social.ProviderError, match="permission"):
        social.request("GET", "https://graph.facebook.com/me")


def test_ig_processing(monkeypatch):
    import pytest

    monkeypatch.setattr(social, "DEMO", False)
    calls = []

    def graph(a, path, *args, **kwargs):
        calls.append(path)
        if path.endswith("/media"):
            return {"id": "container"}
        if path == "container":
            return {"status_code": "FINISHED"}
        return {"id": "published"}

    monkeypatch.setattr(social, "graph", graph)
    with Session.begin() as db:
        m = Media(file="demo.jpg", kind="image")
        db.add(m)
        db.flush()
        post = Post(caption="hello", media=m.id)
        db.add(post)
        db.flush()
        p = Publication(post=post.id, account=1)
        with pytest.raises(social.Wait):
            social.publish(db, p)
        assert social.publish(db, p) == "published" and len(calls) == 3


def test_delivery():
    with Session.begin() as db:
        n = Notice(external="wamid.test", status="Accepted")
        db.add(n)
        for state in ["delivered", "sent", "read", "delivered"]:
            ingest(
                db,
                {
                    "entry": [
                        {
                            "id": "test",
                            "changes": [
                                {
                                    "field": "messages",
                                    "value": {
                                        "statuses": [
                                            {"id": "wamid.test", "status": state}
                                        ]
                                    },
                                }
                            ],
                        }
                    ]
                },
            )
        assert n.status == "Read"


def test_scheduled_cancel(client):
    client.post(
        "/posts", json={"accounts": [2], "caption": "Hi", "due": social.later(120)}
    ).raise_for_status()
    client.post("/posts/1", json={"action": "Cancel"}).raise_for_status()
    tick()
    with Session() as db:
        assert db.get(Publication, 1).status == "Cancelled"


def test_contact_not_shared_cross_account():
    event()
    dm()
    from app.agents.workflow import Incoming, process

    with Session.begin() as db:
        a = Account(platform="Instagram", external="other")
        db.add(a)
        db.flush()
        assert not process(db, a, Incoming(text="Price?", product=1))["decision"][
            "contact_available"
        ]


def test_settings_policy(client):
    client.put(
        "/settings",
        json=dict(
            enabled=True, fallback=True, private=False, retention=30, auto_hide=True
        ),
    ).raise_for_status()
    event("free money click here")
    tick()
    with Session() as db:
        assert db.get(Comment, 1).status == "Simulated Hide"
