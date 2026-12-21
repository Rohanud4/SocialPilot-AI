import pytest
from app.agents.workflow import process
from app.schemas import Incoming
from app.models import Session, Account, Lead, Notice, Job, Customer, Consent, User
from app.core.config import reveal
from app.services import notification
from app.routes.crm import directory, Filters


def turn(text, **kw):
    with Session.begin() as db:
        a = db.query(Account).filter_by(platform="Instagram").first()
        return process(db, a, Incoming(text=text, kind=kw.pop("kind", "DM"), **kw))


@pytest.mark.parametrize(
    "query,team",
    [
        ("Price?", "Sales"),
        ("Product acha nahi hai", "Complaints"),
        ("Dealership partnership", "Marketing"),
        ("Call me", "Sales"),
    ],
)
def test_no_product_consent_and_dedup(query, team, monkeypatch):
    monkeypatch.setattr(notification, "DEMO", False)
    first = turn(query)
    assert not first["lead"]
    second = turn("+1 202-555-0123")
    assert not second["lead"] and second["decision"]["contact_available"] is False
    accepted = turn("yes")
    assert accepted["lead"] and accepted["decision"]["department"] == team
    assert turn(query)["lead"] == accepted["lead"]
    with Session() as db:
        assert db.query(Lead).count() == 1
        n = db.query(Notice).one()
        assert n.status == "Pending" and "disabled" in n.error and not n.external
        assert db.query(Job).filter_by(kind="notify").one().state == "Pending"
        assert "Conversation Summary:" in reveal(
            n.preview
        ) and "Phone Number:" in reveal(n.preview)
        assert "IST" in reveal(n.preview) and "202555" not in n.preview
        assert "202555" not in db.query(Customer).one().phone
    turn("do not call")
    with Session() as db:
        assert not db.query(Customer).one().phone


@pytest.mark.parametrize("text", ["Hi", "Great product", "धन्यवाद", "खूप छान आहे"])
def test_no_contact_request(text):
    r = turn(text)
    assert not r["decision"]["requires_contact"]


def test_directory_authorization_and_workflow(client):
    turn("Price?", product=1)
    turn("+1 202-555-0123", consent="yes")
    r = client.post(
        "/crm/search", json={"mode": "leads", "platform": "Instagram", "department": 1}
    ).json()
    assert r["total"] == 1
    row = r["rows"][0]
    assert row["phone"] == "+12025550123" and row["ist"].endswith("IST")
    assert client.post("/crm/export", json={}).json()["csv"].startswith('"name"')
    assert client.post("/crm/search", json={"end": "2001-01-01"}).json()["total"] == 0
    assert client.put("/crm/contacts/1", json={"name": "Updated"}).is_success
    with Session() as db:
        employee = db.query(User).filter_by(role=2).one()
        data = directory(db, employee, Filters())
        assert (
            len(data) == 1
            and data[0]["name"] == "Updated"
            and data[0]["phone"] == "+12025550123"
        )
    for s in (
        "Assigned",
        "In progress",
        "Contacted",
        "Resolved",
        "Converted",
        "Closed",
    ):
        assert client.post("/leads/1", json={"action": s}).is_success
    assert client.post(
        "/leads/1", json={"action": "Assign", "department": 4}
    ).is_success
    with Session() as db:
        assert db.get(Notice, 1).department == 4
        assert not directory(db, db.query(User).filter_by(role=2).one(), Filters())
    assert client.put(
        "/crm/contacts/1", json={"name": "Updated", "consent": "revoke"}
    ).is_success
    assert not client.post("/crm/search", json={}).json()["rows"]


def test_employee_cannot_export_or_change_consent(client):
    turn("Price?")
    assert client.post(
        "/auth/login", json={"name": "employee", "password": "employee-test"}
    ).is_success
    assert client.post("/crm/export", json={}).status_code == 403
    assert client.put("/crm/contacts/1", json={"name": "Test"}).status_code == 403


def test_revoke_prevents_pending_delivery(monkeypatch):
    monkeypatch.setattr(notification, "DEMO", False)
    turn("Price?")
    turn("+1 202-555-0123", consent="yes")
    turn("do not call")
    with Session() as db:
        assert db.query(Job).filter_by(kind="notify").one().state == "Failed"
        assert not db.query(Notice).one().preview


@pytest.mark.parametrize(
    "text,language",
    [
        ("Price?", "English"),
        ("कीमत क्या है", "Hindi"),
        ("किंमत किती आहे", "Marathi"),
        ("Price kya hai", "Hinglish"),
    ],
)
def test_private_callback_prompt(text, language):
    reply = turn(text)["decision"]
    assert reply["language"] == language
    assert any(term in reply["customer_reply"] for term in ["number", "नंबर"])


@pytest.mark.parametrize(
    "answer", ["Haa", "Haan", "Ha", "Yes", "Ji", "Okay", "Ho", "हो", "हाँ"]
)
def test_intake_consent_first(answer, client):
    turn("Solar camera ka price kya hai")
    assert not client.post("/crm/search", json={}).json()["total"]
    d = turn(answer)["decision"]
    assert (
        d["language"] == "Hinglish"
        and "number" in d["customer_reply"]
        and "call" not in d["customer_reply"].lower()
    )
    with Session() as db:
        assert db.query(Customer).one().consent == "yes"
        assert not db.query(Lead).count()
    assert not turn("12345")["lead"]
    assert turn("98765 43210")["lead"]
    row = client.post("/crm/search", json={}).json()["rows"][0]
    assert row["intake"] == "Completed" and row["phone"] == "+919876543210"
    assert (
        row["product"] == "Solar Camera"
        and row["query"] == "Solar camera ka price kya hai"
    )
    assert row["team"] == "Sales" and row["status"] == "New"
    turn("9876543210")
    assert client.post("/crm/search", json={"mode": "leads"}).json()["total"] == 1
    assert turn("Broken product")["lead"].startswith("CP")
    turn("Stop")
    assert client.post("/crm/search", json={}).json()["total"] == 0


def test_no_implied_agreement(client):
    turn("Haa")
    turn("Price?")
    assert not turn("9876543210")["lead"]
    r = client.post("/crm/search", json={}).json()["rows"][0]
    assert (
        r["intake"] == "Awaiting consent"
        and r["phone"] == "+919876543210"
        and not r["code"]
    )
    assert turn("Ji")["lead"]


def test_no_draft_consent(client):
    from app.models import Message

    turn("Price?")
    with Session.begin() as db:
        db.query(Message).filter_by(sender="AI").one().status = "Draft"
    turn("Haa")
    assert not turn("+1 202-555-0123")["lead"]


def test_phone_alone_is_not_an_inquiry(client):
    assert not turn("9876543210")["lead"]
    assert not turn("Yes")["lead"]
    assert client.post("/crm/search", json={}).json()["total"] == 1


def test_public_phone_is_inbox_only(client):
    turn("Price 9876543210", kind="Comment")
    assert not client.post("/crm/search", json={}).json()["total"]


def test_general_help():
    turn("Please help me")
    turn("Okay")
    r = turn("+1 202-555-0123")
    assert r["lead"] and r["decision"]["department"] == "General Support"


def test_no_unassigned_staff_access():
    turn("9876543210")
    with Session() as db:
        assert not directory(db, User(role=2, department=None), Filters())
        assert not directory(db, User(role=2, department=1), Filters())
