"""No provider writes. Exercise both routes against the isolated test database."""

import pytest
from importlib import import_module
from app.core import config
from app.services import engagement as eng
from app.models import Session, Message, Settings, Comment, Job
from tests.test_pilot import event


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("click here for free money", "Spam"),
        ("you idiot", "Abusive language"),
        ("try https://example.invalid", "Suspicious link"),
        ("broken product, refund please", "Genuine complaint"),
        ("bakawas hai", "Negative feedback"),
    ],
)
def test_safety_rules(text, category):
    event(text)
    with Session() as db:
        c = db.get(Comment, 1)
        assert c.category == category and not c.confidence
        assert not db.query(Job).filter_by(kind="moderate").count()
        if category == "Genuine complaint":
            assert eng.context(db, db.get(Message, c.message))[0].department == 2


def test_reply_scope_and_receipt(client, monkeypatch):
    event("good product")
    with Session.begin() as db:
        m = db.query(Message).filter_by(sender="Customer").one()
        thread, _, account = eng.context(db, m)
        tid = thread.id
        account.demo = False
        account.permissions = "instagram_manage_comments"
        assert (
            not db.get(Settings, 1).auto_comments and not db.get(Settings, 1).auto_dms
        )
    for module in (config, eng, import_module("app.routes.api")):
        monkeypatch.setattr(module, "DEMO", False)
    monkeypatch.setenv("ALLOW_REPLIES", "true")
    url = f"/threads/{tid}"
    data = {"action": "Reply", "text": "Thanks!"}
    assert client.post(url, json=data).status_code == 422
    assert client.post(url, json={**data, "message_id": 9999}).status_code == 422
    r = client.post(url, json={**data, "message_id": m.id})
    assert r.json()["status"] == "Queued"
    assert client.post("/comments/1", json=data).status_code == 409
    c = client.get("/workspace").json()["comments"][0]
    assert c["delivery"]["status"] == "Queued" and not c["delivery"]["external"]
    assert client.get(url).json()["messages"][-1]["id"] == c["delivery"]["id"]
    with Session() as db:
        assert db.query(Job).filter_by(kind="reply").count() == 1


def test_access_and_moderation(client):
    event("good product")
    assert (
        client.post("/comments/1", json={"action": "Escalate"}).json()["status"]
        == "Escalated"
    )
    assert (
        client.post(
            "/auth/login", json={"name": "employee", "password": "employee-test"}
        ).status_code
        == 200
    )
    assert (
        client.post("/comments/1", json={"action": "Reply", "text": "Hi"}).status_code
        == 403
    )
    assert client.post("/comments/1/suggest", json={}).status_code == 403


def test_ai_permission_recheck(monkeypatch):
    event("great")
    with Session.begin() as db:
        m = db.query(Message).filter_by(sender="Customer").one()
        t, _, a = eng.context(db, m)
        a.demo = False
        a.permissions = "instagram_manage_comments instagram_manage_messages"
        monkeypatch.setattr(config, "DEMO", False)
        monkeypatch.setattr(eng, "DEMO", False)
        monkeypatch.setenv("ALLOW_REPLIES", "true")
        s = db.get(Settings, 1)
        assert not eng.automatic(db, m, "Comment")
        s.auto_comments = True
        assert eng.automatic(db, m, "Comment")
        assert not eng.automatic(db, m, "Private reply")
        t.owner = "Paused"
        assert not eng.automatic(db, m, "Comment")
        t.owner = "AI"
        m.status = "Imported"
        assert not eng.automatic(db, m, "Comment")


@pytest.mark.parametrize(
    ("text", "mood", "meaning"),
    [
        ("Bad Product", "negative", "Product dissatisfaction"),
        ("Product acha hai", "positive", "Appreciation"),
        ("Price kya hai?", "neutral", "Product inquiry · potential sales lead"),
        ("Product kaam nahi kar raha", "negative", "Technical complaint"),
        ("खूप छान प्रॉडक्ट आहे", "positive", "Appreciation"),
    ],
)
def test_feedback_separate_from_moderation(text, mood, meaning):
    event(text, platform="Facebook")
    with Session.begin() as db:
        c = db.get(Comment, 1)
        m = db.get(Message, c.message)
        eng.classify(db, m, c)
        assert m.decision["sentiment"] == mood
        assert eng.intent_label(c.category, m.intent, text) == meaning
        assert (
            c.visibility == "Visible"
            and not db.query(Job).filter_by(kind="moderate").count()
        )


def test_withheld_sender_public_only(monkeypatch):
    event("Bad Product", platform="Facebook")
    with Session.begin() as db:
        m = db.query(Message).filter_by(sender="Customer").one()
        t, customer, a = eng.context(db, m)
        m.external = "123_456"
        db.get(Comment, 1).post = "321_123"
        m.decision = {"capabilities": {"can_comment": True, "can_hide": True}}
        a.demo = False
        a.permissions = "pages_manage_engagement"
        customer.external = "unavailable-" + m.external
        monkeypatch.setattr(eng, "DEMO", False)
        monkeypatch.setenv("ALLOW_MANUAL_MODERATION", "true")
        assert eng.unavailable(db, m, "Comment") == ""
        assert eng.unavailable(db, m, "DM")
        assert eng.actions(db, db.get(Comment, 1), m) == ["Hide"]
        customer.external = a.external
        assert eng.unavailable(db, m, "Comment")


@pytest.mark.parametrize(
    ("comments", "dms"), [(False, False), (True, False), (False, True), (True, True)]
)
def test_reply_switches_independent(client, monkeypatch, comments, dms):
    # The isolated test database has no provider credentials. Never dispatch a job.
    event("great")
    event("great", kind="DM")
    changes = dict(
        enabled=True,
        fallback=True,
        retention=90,
        auto_hide=False,
        private=False,
        auto_comments=comments,
        auto_dms=dms,
    )
    client.put("/settings", json=changes).raise_for_status()
    saved = client.get("/workspace").json()["settings"]
    assert all(saved[k] == v for k, v in changes.items())
    with Session.begin() as db:
        sources = (
            db.query(Message).filter_by(sender="Customer").order_by(Message.id).all()
        )
        assert [m.kind for m in sources] == ["Comment", "DM"]
        _, _, a = eng.context(db, sources[0])
        a.demo = False
        a.permissions = "instagram_manage_comments instagram_manage_messages"
        monkeypatch.setattr(config, "DEMO", False)
        monkeypatch.setattr(eng, "DEMO", False)
        monkeypatch.setenv("ALLOW_REPLIES", "true")
        assert [eng.automatic(db, m, m.kind) for m in sources] == [comments, dms]
        assert not eng.automatic(db, sources[0], "Private reply")
        assert not db.query(Job).filter_by(kind="reply").count()
