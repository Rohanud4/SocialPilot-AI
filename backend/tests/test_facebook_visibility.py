"""Regression tests for local validation rules, with no provider writes."""

import pytest
from app.integrations import facebook_public as fb, social
from app.models import Account, Customer, Thread, Message, Session
from app.services.security import add


@pytest.mark.parametrize(
    "node",
    [
        {},
        {"is_hidden": False},
        {"is_private": False},
        {"is_private": True, "is_hidden": False},
        {"is_private": False, "is_hidden": True},
    ],
)
def test_incomplete_visibility_cannot_confirm(node):
    with pytest.raises(social.Wait):
        fb.require_public(node, "reply")


def test_late_author_requires_matching_comment_and_identity():
    with Session.begin() as db:
        a = db.query(Account).filter_by(platform="Facebook").one()
        c = add(
            db,
            Customer(account=a.id, external="unavailable-123_42", name="Unavailable"),
        )
        known = add(db, Customer(account=a.id, external="456", name="Existing profile"))
        t = add(db, Thread(customer=c.id))
        m = Message(thread=t.id, kind="Comment", external="123_42")
        fb.enrich(db, a, m, dict(event="123_43", customer="456"))
        assert c.name == "Unavailable"
        fb.enrich(db, a, m, dict(event=m.external, customer="456"))
        assert c.name == known.name and c.id != known.id and t.customer == c.id
        assert m.decision["matchedCustomer"] == known.id
        fb.enrich(db, a, m, dict(event=m.external, customer="789", name="Other"))
        assert m.decision["facebookAuthor"] == "456"
        assert c.name == known.name and known.external == "456"
