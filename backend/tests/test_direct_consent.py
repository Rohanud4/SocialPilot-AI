import pytest

from app.agents.workflow import process
from app.models import Account, Consent, Lead, Notice, Session
from app.schemas import Incoming
from app.services.direct_consent import permitted


@pytest.mark.parametrize("text", [
    "Call me on +1 202-555-0123. I agree to share my number with the Sales team via WhatsApp.",
    "Mujhe call karo +1 202-555-0123, my number can be shared with Sales team on WhatsApp.",
])
def test_explicit_permission(text):
    assert permitted(text) == "+12025550123"


@pytest.mark.parametrize("text", [
    "Call my friend at +1 202-555-0123 and share with Sales team",
    "Price? +1 202-555-0123",
    "Do not call me +1 202-555-0123, share with Sales team",
])
def test_ambiguous_not_consent(text):
    assert not permitted(text)


@pytest.mark.parametrize("platform", ["Instagram", "Facebook", "YouTube"])
def test_direct_callback(platform):
    with Session.begin() as db:
        account = db.query(Account).filter_by(platform=platform).first()
        result = process(db, account, Incoming(
            event="direct-event",
            platform=platform, kind="Comment" if platform == "YouTube" else "DM",
            customer="direct-customer",
            text="Call me on +1 202-555-0123. I agree to share my number with the Sales team via WhatsApp.",
        ))
        assert result["lead"]
        assert "Thank you" in result["decision"]["customer_reply"]
        assert "202" not in result["decision"]["customer_reply"]
        assert db.query(Consent).filter_by(decision="yes").count() == 1
        assert db.query(Lead).count() == 1
        assert db.query(Notice).count() == 1
        duplicate = process(db, account, Incoming(
            event="direct-event", platform=platform,
            kind="Comment" if platform == "YouTube" else "DM",
            customer="direct-customer", text="Repeated delivery",
        ))
        assert duplicate["duplicate"]
        assert db.query(Notice).count() == 1
