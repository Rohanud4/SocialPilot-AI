import time
import json
import hmac
import hashlib
import pytest
from app.agents import workflow
from app.services import facebook_live, engagement, collection, notification
from app.core import config
from app.integrations import social
from app.models import (
    Session,
    Event,
    Message,
    Job,
    Account,
    Settings,
    ReplyChannel,
    Lead,
    Customer,
    Notice,
    Delivery,
    now,
)
from app.workers import meta_dm as dm, jobs
from app.webhooks import meta


@pytest.fixture(params=["Facebook", "Instagram"])
def channel(request, monkeypatch):
    for module in (
        dm,
        jobs,
        meta,
        config,
        engagement,
        workflow,
        collection,
        facebook_live,
        notification,
        social,
    ):
        monkeypatch.setattr(module, "DEMO", False)
    monkeypatch.setenv("ALLOW_REPLIES", "true")
    monkeypatch.setenv("ALLOW_WHATSAPP", "false")
    monkeypatch.setenv("META_APP_SECRET", "fixture")
    monkeypatch.setattr(dm, "states", {})
    monkeypatch.setattr(
        social, "request", lambda *a, **kw: pytest.fail("Unexpected remote request")
    )
    with Session.begin() as db:
        a = db.query(Account).filter_by(platform=request.param).one()
        a.external = "owner"
        a.demo = False
        a.page_id = "page"
        a.token = config.seal("fixture")
        a.permissions = "instagram_manage_messages pages_messaging"
        db.get(Settings, 1).automation = True
        db.add(
            ReplyChannel(
                account=a.id,
                kind="DM",
                enabled=True,
                verified=now(),
                since=social.later(-300),
            )
        )
    return request.param


def message(mid, text, recipient="owner", author="sender"):
    return {
        "id": mid,
        "message": text,
        "from": {"id": author},
        "to": {"data": [{"id": recipient}]},
        "created_time": social.later(-5),
    }


def test_paginated_recovery_and_limits(channel, monkeypatch):
    calls = []

    def read(a, path, params, state):
        calls.append((path, params.get("after")))
        if path.endswith("/messages"):
            return {"data": [message("older", "Warranty?")]}
        if params.get("after"):
            return {
                "data": [
                    {"id": "b", "messages": {"data": [message("second", "Price?")]}}
                ]
            }
        return {
            "data": [
                {
                    "id": "a",
                    "messages": {
                        "data": [
                            message("self", "echo", author="owner"),
                            message("wrong", "do not process", recipient="other"),
                            message("new", "Hi"),
                        ],
                        "paging": {"next": "unused", "cursors": {"after": "older"}},
                    },
                }
            ],
            "paging": {"next": "unused", "cursors": {"after": "more"}},
        }

    monkeypatch.setattr(dm, "read", read)
    with Session() as db:
        a = db.query(Account).filter_by(platform=channel).one()
        items = dm.scan(a, dm.State(), social.later(-3600))
        assert {i["event"] for i in items} == {"new", "older", "second"}
    assert len(calls) == 6 and all(not p.startswith("http") for p, _ in calls)


def test_signed_push_then_poll_and_consent(client, channel, monkeypatch):
    def webhook(mid, text):
        entry = {
            "id": "owner",
            "messaging": [
                {
                    "timestamp": int(time.time() * 1000),
                    "message": {"mid": mid, "text": text},
                    "sender": {"id": "sender"},
                    "recipient": {"id": "owner"},
                }
            ],
        }
        body = json.dumps(
            {
                "object": "page" if channel == "Facebook" else "instagram",
                "entry": [entry],
            }
        ).encode()
        signature = "sha256=" + hmac.new(b"fixture", body, hashlib.sha256).hexdigest()
        for _ in range(2):
            assert (
                client.post(
                    "/webhooks/meta",
                    content=body,
                    headers={"x-hub-signature-256": signature},
                ).status_code
                == 200
            )
        with Session.begin() as db:
            job = db.query(Job).filter_by(kind="ingest", state="Queued").one()
            jobs.finish(db, job)
            assert job.state == "Done"

    webhook("one", "Installation help")

    def read(*args):
        return {
            "data": [
                {"id": "a", "messages": {"data": [message("one", "Installation help")]}}
            ]
        }

    monkeypatch.setattr(dm, "read", read)
    dm.poll()
    with Session.begin() as db:
        assert db.query(Event).count() == db.query(Delivery).count() == 1
        assert db.query(Job).filter_by(kind="reply").count() == 1
        out = db.query(Message).filter_by(sender="AI").one()
        assert out.status == "AI Generated" and out.decision["contactPrompt"] == "both"
        # Simulate a delivered question only in this isolated regression fixture.
        out.status = "Delivery Verified"
    webhook("two", "Yes")
    with Session.begin() as db:
        assert not db.query(Lead).count()
    webhook("three", "+1 202-555-0123")
    with Session() as db:
        assert db.query(Customer).one().consent == "yes"
        assert db.query(Lead).one().department == 3
        assert db.query(Notice).one().status == "Pending"


def test_missed_push_recovered_once(channel, monkeypatch):
    monkeypatch.setattr(
        dm,
        "read",
        lambda *args: {
            "data": [{"id": "a", "messages": {"data": [message("m", "Price?")]}}]
        },
    )
    dm.poll()
    state = next(iter(dm.states.values()))
    state.due = 0
    dm.poll()
    with Session() as db:
        assert db.query(Job).filter_by(kind="reply").count() == 1
        assert db.query(Event).count() == 1


def test_usage_and_retry():
    s = dm.State()
    s.usage = dm.usage({"business": [{"call_count": 88}]})
    s.complete(0)
    assert s.due - time.monotonic() > 590
    exc = social.Wait("rate limit")
    exc.retry_after = 360
    assert s.fail(exc) == 360
    assert s.fail(social.Unknown()) == 30
    s.complete(1)
    assert not s.failures


def test_scan_resumes_after_read_budget(channel, monkeypatch):
    def read(a, path, params, state):
        state.requests += 1
        n = int(params.get("after", 0))
        return {
            "data": [{"id": str(n), "messages": {"data": [message(str(n), "Hi")]}}],
            "paging": {"next": "unused", "cursors": {"after": str(n + 1)}}
            if n < 11 else {},
        }

    monkeypatch.setattr(dm, "read", read)
    state = dm.State()
    with Session() as db:
        a = db.query(Account).filter_by(platform=channel).one()
        first = dm.scan(a, state, social.later(-3600))
        assert state.partial and state.pages["default"] == "8"
        second = dm.scan(a, state, social.later(-3600))
    assert {i["event"] for i in first + second} >= {str(i) for i in range(12)}


def test_registration_check_is_read_only(monkeypatch):
    import httpx

    monkeypatch.setattr(dm, "DEMO", False)
    monkeypatch.setattr(dm, "subscription_status", {})
    monkeypatch.setenv("META_APP_ID", "123")
    monkeypatch.setenv("META_APP_SECRET", "fixture")
    monkeypatch.setenv("META_WEBHOOK_BASE", "https://active.invalid")

    def get(method, url, key):
        assert method == "GET" and url.endswith("/123/subscriptions")
        return httpx.Response(
            200,
            json={
                "data": [
                    dict(
                        object=k,
                        active=True,
                        callback_url="https://" + host + ".invalid/webhooks/meta",
                        fields=[dict(name="messages")],
                    )
                    for k, host in [("page", "active"), ("instagram", "expired")]
                ]
            },
        )

    monkeypatch.setattr(social, "request", get)
    dm.check_subscriptions()
    assert (
        dm.subscription_status["page"] is True
        and dm.subscription_status["instagram"] is False
    )
    assert "fixture" not in str(dm.subscription_status)
