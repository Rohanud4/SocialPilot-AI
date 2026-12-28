import pytest
from app.models import (
    Session,
    Account,
    Product,
    Customer,
    Message,
    Settings,
    Lead,
    CommentCase,
    Notice,
    Publication,
    Post,
)
from app.agents.workflow import process
from app.schemas import Incoming
from app.services.comment_intake import Policy


@pytest.fixture
def catalog():
    with Session.begin() as db:
        db.get(Settings, 1).comment_policy = Policy(
            enabled=True, manual=False
        ).model_dump()
        for n in range(3):
            p = Product(name=f"Widget {n}")
            db.add(p)
            db.flush()
            for post in [str(n), str(n) + "b"]:
                obj = Post(product=p.id)
                db.add(obj)
                db.flush()
                for a in db.query(Account).filter(
                    Account.platform.in_(["Instagram", "Facebook"])
                ):
                    db.add(
                        Publication(
                            account=a.id,
                            external=post,
                            post=obj.id,
                            url="https://example.org/" + post,
                        )
                    )


def send(event, post="0", text="Price?", platform="Instagram", kind="Comment"):
    with Session.begin() as db:
        a = db.query(Account).filter_by(platform=platform).first()
        return process(
            db,
            a,
            Incoming(
                event=event,
                kind=kind,
                post=post,
                text=text,
                platform=platform,
                customer="customer",
            ),
        )


def known():
    send("intro", text="Call me +1 202-555-0123")


def test_three_products(catalog, client):
    known()
    for n in ("1", "2", "1b"):
        result = send("ev" + n, n)
        assert result["decision"]["customer_reply"]
    send("different", "1")
    assert send("different", "1")["duplicate"]
    with Session() as db:
        customer = db.query(Customer).one()
        assert db.query(Lead).count() == 3
        assert db.query(Lead).filter_by(status="Pending Consent").count() == 2
        assert not db.query(Notice).count()
        rows = db.query(Message).filter_by(sender="Customer").order_by(Message.id).all()
        assert rows[1].interest_lead == rows[3].interest_lead == rows[4].interest_lead
        assert rows[1].interest_lead != rows[0].interest_lead
        url = f"/crm/customers/{customer.id}/history"
    data = client.get(url).json()
    assert data["total"] == 5 and data["products"] == 3 and len(data["leads"]) == 3
    assert client.get(url + "?post=1").json()["total"] == 2
    response = client.post(
        "/crm/search", json={"mode": "leads", "product": "Widget 1"}
    ).json()
    assert response["total"] == 1 and response["rows"][0]["returning"]


def test_reply_repeat_scope(catalog):
    from app.services.engagement import repeated
    from app.core.config import reveal

    send("first", "0")
    send("other", "0b")
    send("same", "0")
    with Session.begin() as db:
        first = (
            db.query(Message)
            .filter_by(sender="AI", kind="Comment")
            .order_by(Message.id)
            .first()
        )
        first.status = "Sent"
        db.flush()
        other = db.query(Message).filter_by(external="other").one()
        same = db.query(Message).filter_by(external="same").one()
        assert not repeated(db, other, reveal(first.body))
        assert repeated(db, same, reveal(first.body))


def test_default_flow_existing_profile(catalog):
    known()
    with Session.begin() as db:
        db.get(Settings, 1).comment_policy = None
    send("new-post", "2")
    send("another", "2b")
    with Session() as db:
        assert db.query(Lead).count() == 2
        assert db.query(Lead).filter_by(status="Pending Consent").count() == 1
        assert not db.query(Notice).count()


def test_unknown_resolved_by_publication(catalog):
    known()
    send("unknown", "unmapped")
    with Session.begin() as db:
        original = db.query(Lead).filter_by(product=None).one().id
        source = (
            db.query(Publication)
            .filter_by(external="2")
            .join(Account)
            .filter(Account.platform == "Instagram")
            .one()
        )
        source.external="unmapped"
    send("identified", "unmapped")
    with Session() as db:
        assert db.query(Lead).count() == 2
        assert db.get(Lead, original).product_text == "Widget 2"


def test_close_unknown_complaints(catalog):
    known()
    with Session.begin() as db:
        db.query(Lead).one().status = "Closed"
    send("again", "0")
    send("unknown", "new")
    send("unknown2", "new2")
    send("bad", "1", "Product arrived damaged")
    send("late", "2", "Delivery is late")
    with Session() as db:
        assert db.query(Lead).count() == 4
        assert db.query(Lead).filter_by(product=None).count() == 2
        assert (
            db.query(CommentCase).filter_by(kind="Complaint", parent=None).count() == 2
        )


def test_verified_link(catalog, client):
    known()
    send("intro", "0", "Great product", "Facebook")
    with Session() as db:
        ids = [c.id for c in db.query(Customer).order_by(Customer.id)]
    path = f"/crm/customers/{ids[0]}"
    assert (
        client.post(
            path + "/link", json={"other": ids[1], "independentlyVerified": False}
        ).status_code
        == 422
    )
    assert (
        client.post(
            path + "/link", json={"other": ids[1], "independentlyVerified": True}
        ).status_code
        == 200
    )
    send("next", "0", platform="Facebook")
    send("other", "1", platform="Facebook")
    data = client.get(path + "/history").json()
    assert len(data["leads"]) == 2 and data["total"] == 4
    with Session() as db:
        assert not db.get(Customer, ids[1]).phone


def test_dm_new_product(catalog):
    known()
    result = send("dm", "", "Price for Widget 1", "Instagram", "DM")
    assert result["decision"]["product"] == "Widget 1", str(result["trace"])
    with Session() as db:
        assert db.query(Lead).count() == 2
        assert (
            db.query(Lead).filter_by(status="Pending Consent").one().product_text
            == "Widget 1"
        )
        assert not db.query(Notice).count()
