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
