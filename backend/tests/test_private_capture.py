import pytest
from app.agents.workflow import process
from app.schemas import Incoming
from app.core.config import reveal
from app.models import (
    Session,
    Account,
    Thread,
    Customer,
    Lead,
    Settings,
    Notice,
    Consent,
    Message,
    Product,
)
from app.routes.read import analytics


def turn(text, platform="Instagram", **kwargs):
    with Session.begin() as db:
        a = db.query(Account).filter_by(platform=platform).first()
        return process(
            db,
            a,
            Incoming(
                customer="sender",
                name="same",
                platform=platform,
                kind="DM",
                text=text,
                **kwargs,
            ),
        )


def policy(**kwargs):
    with Session.begin() as db:
        db.get(Settings, 1).capture = kwargs


def test_fresh_explicit_callback_after_optout():
    turn("Do not call")
    turn("Price?")
    result = turn("Please call me, my number is +1 202-555-0123")
    with Session() as db:
        customer = db.query(Customer).one()
        assert customer.consent == "yes" and customer.phone
        assert db.query(Consent).filter_by(decision="no").count()
        assert db.query(Consent).filter_by(decision="yes").count()


@pytest.mark.parametrize(
    "q,expected",
    [
        ("ptrice", "Sales"),
        ("Details", "Sales"),
        ("intrested", "Sales"),
        ("Dealer enquiry", "Sales"),
        ("Urgent installation", "Customer Support"),
        ("Need warranty", "Customer Support"),
        ("Returns", "Customer Support"),
        ("Broken product", "Complaints"),
        ("Partnership", "Marketing"),
        ("Help", "General Support"),
    ],
)
@pytest.mark.parametrize("platform", ["Instagram", "Facebook"])
def test_first_reply(q, expected, platform):
    d = turn(q, platform)["decision"]
    assert d["department"] == expected and "number" in d["customer_reply"]
    assert d["captureStage"] == "AWAITING_CONTACT"
    assert not turn("+1 202-555-0123", platform)["lead"]
    lead = turn("yes", platform)
    assert lead["lead"] and lead["decision"]["department"] == expected
    assert lead["decision"]["captureStage"] == "DEPARTMENT_ASSIGNED"
    with Session() as db:
        assert db.query(Lead).one().capture["consentAt"]
        assert "202555" not in str(db.query(Thread).one().capture)


def test_timing_across_sessions_and_limit():
    policy(timing=2, retries=0, instructions={"1": "quantity"})
    assert "number" not in turn("Hlo")["decision"]["customer_reply"]
    assert "many units" in turn("Price")["decision"]["customer_reply"]
    assert "number" in turn("Details")["decision"]["customer_reply"]
    assert "number" not in turn("Interested")["decision"]["customer_reply"]
    with Session() as db:
        assert db.query(Thread).one().capture["both"] == 1


def test_identical_names_are_separate():
    turn("Price")
    turn("+1 202-555-0123")
    assert turn("Yes")["lead"]
    assert not turn("Price", "Facebook")["lead"]
    with Session() as db:
        assert db.query(Customer).count() == 2 and db.query(Lead).count() == 1


def test_decline_then_support():
    turn("Price")
    turn("+1 202-555-0123")
    assert (
        "without a call"
        in turn("I do not want to share my phone")["decision"]["customer_reply"]
    )
    assert "number" not in turn("installation help")["decision"]["customer_reply"]
    with Session() as db:
        assert db.query(Customer).one().consent == "no" and not db.query(Lead).count()


@pytest.mark.parametrize("cfg", [{"enabled": False}, {"instagram": False}])
def test_off(cfg):
    policy(**cfg)
    assert "number" not in turn("Price")["decision"]["customer_reply"]
    assert not turn("Call me at +1 202-555-0123")["lead"]
    with Session() as db:
        assert not db.query(Customer).one().phone


def test_unassigned():
    policy(assign=False)
    turn("Price")
    assert turn("Call me at +1 202-555-0123")["lead"]
    with Session() as db:
        assert not db.query(Lead).one().department and not db.query(Notice).count()
        analytics(db)


def test_multi_products():
    with Session.begin() as db:
        db.add(Product(name="Test Camera"))
        db.add(Product(name="Test Light"))
    turn("Price for Test Camera and Test Light")
    turn("yes")
    assert turn("+1 202-555-0123")["lead"]
    with Session() as db:
        assert "Test Camera" in db.query(Lead).one().product_text
        assert "Test Light" in db.query(Lead).one().product_text


def test_human_request():
    turn("Speak to a manager")
    with Session() as db:
        t = db.query(Thread).one()
        assert t.owner == "Human" and t.capture["stage"] == "HUMAN_HANDOVER"
        assert not db.query(Message).filter_by(sender="AI").count()


def test_recognition_off():
    turn("Price")
    turn("yes")
    turn("+1 202-555-0123")
    policy(recognition=False)
    assert not turn("Installation")["lead"]


def test_natural_number_standalone():
    assert not turn("My number is +1 202-555-0123")["lead"]
    assert not turn("yes")["lead"]
    assert turn("Price")["lead"]


def test_settings_roundtrip(client):
    payload = dict(
        enabled=True,
        auto_hide=False,
        fallback=True,
        private=False,
        retention=90,
        capture={"messenger": False, "timing": 2, "instructions": {"1": "city"}},
    )
    assert client.put("/settings", json=payload).status_code == 200
    with Session() as db:
        cfg = db.get(Settings, 1)
        assert cfg.capture["timing"] == 2 and not cfg.capture["messenger"]
    payload["capture"]["retries"] = 8
    assert client.put("/settings", json=payload).status_code == 422
    assert "number" not in turn("price", "Facebook")["decision"]["customer_reply"]
    assert "city" in turn("price")["decision"]["customer_reply"]


def test_yes_and_phone_together():
    turn("Price")
    result = turn("Yes, +1 202-555-0123")
    assert result["lead"] and result["decision"]["department"] == "Sales"


def test_replay_and_mobile_validation():
    turn("price")
    assert not turn("123")["lead"]
    assert turn("Call me +1 202-555-0123", event="same")["lead"]
    assert turn("Call me +1 202-555-0123", event="same") == {"duplicate": True}
    with Session() as db:
        assert db.query(Lead).count() == 1 and db.query(Consent).count() == 1


@pytest.mark.parametrize("platform", ["Instagram", "Facebook"])
@pytest.mark.parametrize("text", ["Price?", "Price kya hai", "कीमत क्या है", "किंमत किती आहे"])
def test_private_disclosure_number(platform, text):
    question = turn(text, platform)["decision"]["customer_reply"]
    assert "Sales" in question and "WhatsApp" in question
    with Session.begin() as db:
        m = db.query(Message).filter_by(sender="AI").one()
        m.status, m.external = "Sent", "receipt"
    result = turn("My number is +1 202-555-0123", platform)
    assert result["lead"] and result["decision"]["contact_available"]
    assert not turn("Broken product", platform)["lead"]


@pytest.mark.parametrize("answer", ["The courier is +1 202-555-0123", "Order ID +1 202-555-0123", "No calls +1 202-555-0123"])
def test_unrelated_number_not_callback(answer):
    turn("Price?")
    with Session.begin() as db:
        m = db.query(Message).filter_by(sender="AI").one()
        m.status, m.external = "Delivered", "receipt"
    assert not turn(answer)["lead"]
    with Session() as db:
        assert not db.query(Customer).one().phone
        assert not db.query(Consent).filter_by(decision="yes").count()


@pytest.mark.parametrize("reason", ["stale", "draft", "edited", "different_department", "optout"])
def test_private_number_needs_current_disclosure(reason):
    from app.core.config import seal

    turn("Price?")
    with Session.begin() as db:
        prompt = db.query(Message).filter_by(sender="AI").one()
        prompt.status, prompt.external = "Sent", "receipt"
        if reason == "stale":
            prompt.source_time = "2020-01-01T00:00:00+00:00"
        elif reason == "draft":
            prompt.status = "Draft"
        elif reason == "edited":
            prompt.body = seal("What is your order number?")
        elif reason == "different_department":
            prompt.decision = {"callbackScope": [2, "Complaints", None, ""]}
        else:
            db.query(Customer).one().consent = "no"
    assert not turn("+1 202-555-0123")["lead"]
    with Session() as db:
        assert not db.query(Consent).filter_by(decision="yes").count()


def test_contextual_consent_reuse_does_not_repeat_request():
    turn("Solar camera price?")
    with Session.begin() as db:
        prompt = db.query(Message).filter_by(sender="AI").one()
        prompt.status, prompt.external = "Delivery Verified", "receipt"
    first = turn("+1 202-555-0123")["lead"]
    again = turn("Solar camera price?")
    assert first and again["lead"] == first
    assert "number" not in again["decision"]["customer_reply"]
    with Session() as db:
        assert db.query(Consent).count() == db.query(Notice).count() == 1


def test_draft_does_not_supersede_delivered_callback_request():
    from app.core.config import seal

    turn("Price?")
    with Session.begin() as db:
        prompt = db.query(Message).filter_by(sender="AI").one()
        prompt.status, prompt.external = "Sent", "receipt"
        db.add(Message(thread=prompt.thread, kind="Private reply", sender="AI",
                       body=seal("Unsent draft"), status="Draft"))
    assert turn("+1 202-555-0123")["lead"]
