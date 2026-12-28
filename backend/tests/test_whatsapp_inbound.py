import time
from types import SimpleNamespace

import httpx
import pytest

from app.models import Job, Message, Session, Settings, Thread
from app.services import whatsapp as wa
from app.webhooks.meta import ingest
from app.workers.jobs import run_job


@pytest.fixture
def incoming(monkeypatch):
    monkeypatch.setattr(wa, "DEMO", False)
    monkeypatch.setattr(wa, "approved", lambda kind: kind == "reply")
    for key, value in {
        "WHATSAPP_BUSINESS_ACCOUNT_ID": "123",
        "WHATSAPP_PHONE_NUMBER_ID": "456",
        "WHATSAPP_ACCESS_TOKEN": "testing",
        "ALLOW_WHATSAPP_REPLIES": "true",
        "WHATSAPP_REPLIES_FROM": "2020-01-01T00:00:00+00:00",
    }.items():
        monkeypatch.setenv(key, value)
    with Session.begin() as db:
        db.get(Settings, 1).automation = True
    value = {
        "metadata": {"phone_number_id": "456"},
        "messages": [
            {
                "type": "text",
                "from": "15550101010",
                "timestamp": str(int(time.time())),
                "id": "wamid.in",
                "text": {"body": "hello"},
            }
        ],
    }
    return {
        "object": "whatsapp_business_account",
        "entry": [{"id": "123", "changes": [{"field": "messages", "value": value}]}],
    }


@pytest.mark.parametrize("code", [200, 403])
def test_receive(incoming, monkeypatch, code):
    calls = []

    def post(url, **kwargs):
        assert url.endswith("/456/messages")
        assert kwargs["json"]["context"]["message_id"] == "wamid.in"
        calls.append(kwargs["json"]["text"]["body"])
        return httpx.Response(
            code, json={"messages": [{"id": "wamid.out"}], "error": {"code": 190}}
        )

    monkeypatch.setattr(wa.httpx, "post", post)
    monkeypatch.setattr(
        wa.provider,
        "analyze",
        lambda *_, **kw: SimpleNamespace(
            customer_reply="Hi there!", intent="General Support"
        ),
    )
    with Session.begin() as db:
        ingest(db, incoming)
        ingest(db, incoming)
        assert db.query(Message).count() == 1
        jid = db.query(Job).filter_by(kind="wa_reply").one().id
    run_job(jid)
    run_job(jid)
    assert calls == ["Hi there!"]
    with Session.begin() as db:
        out = db.query(Message).filter_by(sender="AI").one()
        if code == 403:
            assert out.status == "Failed" and "190" in out.error
            return
        assert out.status == "Accepted"
        value = incoming["entry"][0]["changes"][0]["value"]
        value.pop("messages")
        for state in ("delivered", "sent", "delivered"):
            value["statuses"] = [{"id": "wamid.out", "status": state}]
            ingest(db, incoming)
        assert out.status == "Delivered"


def test_greeting_timeout(monkeypatch):
    def timeout(*args, **kw):
        raise httpx.ReadTimeout("timeout")

    monkeypatch.setattr(wa.provider, "analyze", timeout)
    result = wa.workflow.invoke({"text": "hello", "history": []})
    assert result["engine"] == "Greeting fallback"
    assert result["error"] == "ReadTimeout"
    assert "reply" not in wa.workflow.invoke({"text": "refund", "history": []})


def test_protections(incoming):
    with Session.begin() as db:
        entry = incoming["entry"][0]
        entry["id"] = "999"
        ingest(db, incoming)
        assert db.query(Message).count() == 0
        entry["id"] = "123"
        item = entry["changes"][0]["value"]["messages"][0]
        item["text"]["body"] = "stop"
        ingest(db, incoming)
        item.update(id="wamid.next", text={"body": "hello"})
        ingest(db, incoming)
        assert db.query(Thread).count() == 1
        assert db.query(Message).count() == 2
        assert not db.query(Job).filter_by(kind="wa_reply").first()


def test_dataset_hello(incoming, monkeypatch):
    from app.models import ResponseExample

    with Session.begin() as db:
        db.add(
            ResponseExample(
                message="Hello",
                reply="Hi!",
                action="reply",
                channel="any",
                intent="greeting",
            )
        )
        db.flush()
        sample = wa.dataset_answer(db, "hello!")
        monkeypatch.setattr(
            wa.provider, "analyze", lambda *a, **k: pytest.fail("unnecessary AI call")
        )
        assert wa.workflow.invoke({"dataset": sample})["reply"] == "Hi!"


@pytest.mark.parametrize("team", ["Sales", "Complaints"])
def test_department_chat(incoming, monkeypatch, team):
    from app.core.config import seal
    from app.integrations import social
    from app.models import Account, Customer, Dept, Event, Lead, now
    from app.services import notification as n

    for module in (n, social):
        monkeypatch.setattr(module, "DEMO", False)
        monkeypatch.setattr(module, "approved", lambda k: k == "notify")
    monkeypatch.setenv("WHATSAPP_FORWARD_FROM", "2020-01-01T00:00:00+00:00")
    dest = "12025550124" if team == "Sales" else "12025550125"
    incoming["entry"][0]["changes"][0]["value"]["messages"][0]["from"] = dest
    calls = []

    def graph(account, path, method, json):
        calls.append(json)
        return {"messages": [{"id": "wamid.example"}]}

    monkeypatch.setattr(social, "graph", graph)
    with Session.begin() as db:
        ingest(db, incoming)
        dep = db.query(Dept).filter_by(name=team).one()
        dep.phone = seal("+" + dest)
        dep.optin = True
        account = wa.add(
            db, Account(platform="Instagram", external="business", demo=False)
        )
        c = wa.add(
            db,
            Customer(
                account=account.id,
                external="buyer",
                consent="yes",
                phone=seal("+12025550123"),
            ),
        )
        thread = wa.add(db, Thread(customer=c.id))
        event = wa.add(db, Event(account=account.id, external="inquiry"))
        source = wa.add(
            db,
            Message(
                thread=thread.id,
                event=event.id,
                sender="Customer",
                external="inquiry",
                source_time=now(),
                body=seal("Please call"),
            ),
        )
        lead = wa.add(
            db,
            Lead(
                thread=thread.id,
                event=event.id,
                department=dep.id,
                intent=team,
                capture={"consentAt": now()},
            ),
        )
        assert not n.blockers(db, dep, lead)
        notice = n.notification(db, dep, lead)
        assert n.notification(db, dep, lead).id == notice.id
        assert notice.status == "Queued"
        assert social.notify(db, notice) == "wamid.example"
        assert (
            len(calls) == 1
            and calls[0]["to"] == dest
            and team in calls[0]["text"]["body"]
        )
        c.consent = "no"
        assert n.blockers(db, dep, lead)
        c.consent = "yes"
        source.source_time = "2019-01-01T00:00:00+00:00"
        assert "historical" in n.blockers(db, dep, lead)
        dep.optin = False
        assert "opt-in" in n.blockers(db, dep, lead)
