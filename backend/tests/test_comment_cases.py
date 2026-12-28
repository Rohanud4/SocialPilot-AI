import pytest

from app.agents.workflow import process
from app.core.config import reveal
from app.models import (
    Account,
    CommentCase,
    Customer,
    Job,
    Lead,
    Notice,
    Product,
    Session,
    Settings,
)
from app.schemas import Incoming
from app.services.comment_intake import Policy


def send(text, event="1", platform="Instagram", **opts):
    with Session.begin() as db:
        db.get(Settings, 1).comment_policy = Policy(enabled=True, **opts).model_dump()
        a = db.query(Account).filter_by(platform=platform).first()
        return process(
            db, a, Incoming(platform=platform, text=text, event=event, post="media")
        )


def test_verified_price_and_filter(client):
    with Session.begin() as db:
        p = Product(name="Camera Alpha")
        db.add(p)
        db.flush()
        pid = p.id
    assert (
        client.put(
            f"/products/{pid}/details",
            json={"price": "1499", "url": "https://example.org/camera"},
        ).status_code
        == 200
    )
    result = send("Camera Alpha price?", manual=False)
    assert "INR 1499" in result["decision"]["customer_reply"]
    assert (
        client.post("/comment-cases/search?kind=Lead", json={"search": "Alpha"}).json()[
            "total"
        ]
        == 1
    )


def test_private_confirmation_links_one_case(client):
    send("Price kya hai?")
    with Session.begin() as db:
        a = db.query(Account).filter_by(platform="Instagram").first()
        process(
            db,
            a,
            Incoming(
                kind="DM",
                event="follow",
                text="Please call me +1 202-555-0123",
                consent="yes",
            ),
        )
        row = db.query(CommentCase).one()
        assert row.lead == db.query(Lead).one().id and row.status == "Confirmed"
    result = client.post("/crm/search", json={"mode": "leads", "source": "DM"}).json()
    assert result["total"] == 1


def test_public_number_followup_requires_private_consent():
    from app.models import Consent, Message

    send("Price?", event="price", manual=False, consentDM=True)
    send("+1 202-555-0123", event="number", manual=False, consentDM=True)
    with Session() as db:
        msg = db.query(Message).filter_by(sender="Customer").order_by(Message.id.desc()).first()
        assert msg.status == "Review"
        assert (msg.decision or {}).get("privateConsentOnly")
        assert not db.query(Consent).filter_by(decision="yes").count()
        assert not db.query(Notice).count()


@pytest.mark.parametrize(
    "text",
    [
        "Don't call me on +1 202-555-0123",
        "Call me on 123",
        "Call me +1 202-555-0123 or +1 202-555-0199",
    ],
)
def test_unconfirmed(text):
    send(text)
    with Session() as db:
        assert db.query(Lead).count() == 0 and db.query(Notice).count() == 0


def test_queued_private_rechecks_policy(monkeypatch):
    from app.models import Message
    from app.services import comment_intake
    from app.workers import jobs

    monkeypatch.setattr(comment_intake, "DEMO", False)
    monkeypatch.setattr(comment_intake.eng, "automatic_block", lambda *a, **k: "")
    send("Product arrived damaged", apology=True, manual=False, replies=False)
    send("Product arrived damaged", "2", apology=True, manual=False, replies=False)
    with Session.begin() as db:
        job = db.query(Job).filter_by(kind="reply").one()
        db.get(Settings, 1).comment_policy = {}
        jobs.finish(db, job)
        assert job.state == "Failed" and not db.get(Message, job.target).external


@pytest.mark.parametrize(
    "text,category",
    [
        ("Delivery is very late", "Delivery"),
        ("Product quality is not good", "Quality"),
        ("My product arrived damaged", "Damage"),
        ("Refund please", "Refund"),
        ("खराब", "Quality"),
    ],
)
def test_complaint(client, text, category):
    send(text)
    assert send(text)["duplicate"]
    r = client.get("/comment-cases").json()["rows"][0]
    assert r["category"] == category and r["kind"] == "Complaint"
    assert r["visibility"] == "Visible" and r["dmStatus"] == "Draft"
    assert "Shoption" in r["dm"] and r["team"] == "Complaints"
    assert client.post("/complaints/1", json={"status": "Resolved"}).json()["resolved"]
    with Session() as db:
        assert not db.query(Job).count() and not db.query(Notice).count()


@pytest.mark.parametrize(
    "text",
    [
        "Price kya hai?",
        "मला हे प्रॉडक्ट पाहिजे.",
        "Mujhe ye product chahiye",
        "Is this product available?",
    ],
)
def test_pending(client, text):
    send(text, platform="Facebook")
    send(text, "2", "Facebook")
    data = client.get("/comment-cases?kind=Lead").json()
    assert data["total"] == 1
    assert data["rows"][0]["status"] == "Pending Consent"
    assert data["rows"][0]["product"] == "Unknown Product"


def test_numbers(client):
    send("Interested +1 202-555-0123")
    with Session() as db:
        assert db.query(Lead).one().status == "Pending Consent"
        assert reveal(db.query(CommentCase).one().phone) == "+12025550123"
        assert reveal(db.query(Customer).one().phone) == "+12025550123"
        assert db.query(Customer).one().consent == "unknown"
    send("Please call me on +1 202-555-0123", "2")
    send("Please call me on +1 202-555-0123", "3")
    with Session() as db:
        assert db.query(Lead).count() == 1
        assert not db.query(Notice).count()
    assert "202-555" not in client.get("/comment-cases").text


def test_catalog(client):
    with Session.begin() as db:
        db.add_all([Product(name="Lens One"), Product(name="Lens Two")])
    send("Lens One price?")
    send("Lens One Lens Two price?", "2")
    assert client.get("/comment-cases?product=Lens").json()["total"] == 1
    assert (
        client.get("/comment-cases").json()["rows"][0]["product"] == "Unknown Product"
    )


def test_policy(client):
    assert client.post("/comment-policy", json={"threshold": 0.1}).status_code == 422
    assert client.post("/comment-policy", json={"enabled": True}).json()["policy"][
        "manual"
    ]
    send("Free money click here")
    with Session() as db:
        assert not db.query(Job).count()


@pytest.mark.parametrize(
    "phrase",
    [
        "Call me",
        "Please call me",
        "Contact me on this number",
        "Mujhe call karo",
        "Is number par contact karo",
        "मला कॉल करा",
    ],
)
def test_callback_after_number(phrase):
    from app.services.comment_intake import contact_details

    assert contact_details("@shop.test +91 98765 43210 " + phrase) == (
        "+919876543210",
        True,
    )


@pytest.mark.parametrize("platform", ["Instagram", "Facebook"])
def test_callback_origin_only(client, monkeypatch, platform):
    from app.agents import workflow
    from app.integrations import social
    from app.models import Consent, Message, ReplyChannel, Thread
    from app.services import comment_intake, engagement

    with Session.begin() as db:
        a = db.query(Account).filter_by(platform=platform).first()
        cfg = db.get(Settings, 1)
        cfg.automation = True
        for kind in ("Comment", "DM"):
            db.add(
                ReplyChannel(account=a.id, kind=kind, enabled=True, verified="verified")
            )
    monkeypatch.setattr(comment_intake, "DEMO", False)
    monkeypatch.setattr(workflow, "DEMO", False)
    monkeypatch.setattr(engagement, "approved", lambda _: True)
    text = "@shop 9876543210 call me"
    send(text, platform=platform, callbackDM=True, manual=True)
    assert send(text, platform=platform, callbackDM=True, manual=True)["duplicate"]
    with Session() as db:
        c = db.query(Customer).one()
        assert c.consent == "yes" and reveal(c.phone) == "+919876543210"
        assert db.query(Consent).one().source == "1"
        lead = db.query(Lead).one()
        assert lead.department == 1 and lead.status == "New"
        assert db.query(Thread).one().intake == "Completed"
        assert db.query(Job).filter_by(kind="reply").count() == 1
        assert not db.query(Notice).count()
        out = db.query(Message).filter_by(sender="AI").all()
        assert len(out) == 1
        for m in out:
            assert m.reply_key and not m.external
            assert "98765" not in reveal(m.body) and "contact you shortly" in reveal(m.body)
        a = db.get(Account, c.account)
        a.permissions = "pages_messaging"
        calls = []
        monkeypatch.setattr(
            social,
            "graph",
            lambda a, path, method, **kw: (
                calls.append((path, kw)) or {"id": "reply", "message_id": "dm"}
            ),
        )
        monkeypatch.setattr(social, "facebook_target", lambda *a: None)
        for m in out:
            social.reply(db, m)
        assert [path for path, _ in calls] == [
            "1/replies" if platform == "Instagram" else "1/comments"
        ]
    for mode in ["contacts", "leads"]:
        assert (
            client.post("/crm/search", json={"mode": mode, "source": "Comment"}).json()[
                "total"
            ]
            == 1
        )


def test_nested_verified_same_root(monkeypatch):
    from app.integrations import social
    from app.models import Message

    send("Price?", "nest")
    with Session() as db:
        m = db.query(Message).filter_by(sender="AI", kind="Comment").one()
        m.external = "answer"
        payload = {"parent_id": "root", "media": {"id": "media"}, "hidden": False}
        monkeypatch.setattr(
            social,
            "graph",
            lambda a, key, **kw: dict(
                payload, id=key, text=reveal(m.body), **{"from": {"id": a.external}}
            ),
        )
        social.verify_reply(db, m)
        payload["hidden"] = True
        with pytest.raises(social.Wait):
            social.verify_reply(db, m)


def test_callback_no_assignment_no_promise(client):
    from app.models import Message

    send("Please call me 9876543210", assign=False)
    with Session() as db:
        assert db.query(Lead).one().department is None
        assert "sales team" not in reveal(
            db.query(Message).filter_by(kind="Comment", sender="AI").one().body
        )
    row = client.get("/comment-cases").json()["rows"][0]
    assert row["dmStatus"] != "Queued"
    assert row["publicStatus"] == "Preview"


def test_nested_webhook_keeps_parent_media_and_product():
    import time

    from app.models import Comment, Message, Post, Publication
    from app.webhooks.meta import instagram_entry

    with Session.begin() as db:
        a = db.query(Account).filter_by(platform="Instagram").first()
        a.demo = False
        a.external = "shop"
        db.get(Settings, 1).comment_policy = Policy(enabled=True).model_dump()
        product = Product(name="Example Lens")
        db.add(product)
        db.flush()
        post = Post(caption="Example Lens")
        db.add(post)
        db.flush()
        db.add(
            Publication(
                account=a.id,
                post=post.id,
                external="reel",
                url="https://example.org/reel",
            )
        )

        def ingest(key, text, **fields):
            value = {
                "from": {"id": "buyer", "username": "buyer"},
                "id": key,
                "text": text,
                **fields,
            }
            instagram_entry(
                db,
                {
                    "id": "shop",
                    "time": int(time.time()),
                    "changes": [{"field": "comments", "value": value}],
                },
                1,
                False,
            )

        ingest("root", "price?", media={"id": "reel"})
        ingest("child", "@shop 9876543210 call me", parent_id="root")
        ingest("child", "@shop 9876543210 call me", parent_id="root")
        lead = db.query(Lead).one()
        assert lead.product == product.id and lead.status == "New"
        child = db.query(Message).filter_by(external="child").one()
        assert (
            child.interest_lead == lead.id
            and child.post_url == "https://example.org/reel"
        )
        assert db.query(Comment).filter_by(message=child.id).one().post == "reel"


@pytest.mark.parametrize("platform", ["Instagram", "Facebook"])
def test_final_complaint_flow(platform, monkeypatch):
    from app.workers import jobs
    from app.models import Comment, Message, ReplyChannel
    from app.services import comment_intake, engagement
    from app.integrations import social

    with Session.begin() as db:
        a = db.query(Account).filter_by(platform=platform).first()
        a.permissions = "pages_messaging"
        cfg = db.get(Settings, 1)
        cfg.automation = cfg.private = True
        for kind in ("Comment", "DM"):
            db.add(
                ReplyChannel(account=a.id, kind=kind, enabled=True, verified="verified")
            )
    monkeypatch.setattr(comment_intake, "DEMO", False)
    monkeypatch.setattr(engagement, "approved", lambda _: True)
    monkeypatch.setattr(jobs, "approved", lambda _: True)
    monkeypatch.setattr(jobs, "DEMO", False)
    calls = []
    monkeypatch.setattr(
        social,
        "graph",
        lambda a, path, method, **kw: (
            calls.append(kw["json"]) or {"message_id": "private-id"}
        ),
    )
    send("Bad product", platform=platform, manual=True, apology=True)
    with Session.begin() as db:
        ticket = db.query(CommentCase).one()
        assert ticket.kind == "Complaint" and ticket.department == 2
        comment = db.query(Comment).one()
        assert comment.status == "Review"
        assert engagement.deletion_block(db, comment, db.get(Message, comment.message))
        msg = db.query(Message).filter_by(sender="AI").one()
        assert msg.kind == "Private reply" and msg.status == "Queued"
        assert reveal(msg.body).startswith("Hi! We noticed your recent comment")
        job = db.query(Job).one()
        job.demo = False
        key = job.id
    jobs.run_job(key)
    jobs.run_job(key)
    assert len(calls) == 1 and calls[0]["recipient"] == {"comment_id": "1"}
    with Session.begin() as db:
        assert db.get(Job, key).state == "Done"
        msg = db.query(Message).filter_by(sender="AI").one()
        assert msg.external == "private-id" and msg.status == "Sent"
        ticket = db.query(CommentCase).one()
        a = db.query(Account).filter_by(platform=platform).first()
        process(
            db,
            a,
            Incoming(
                platform=platform,
                kind="DM",
                event="follow",
                text="Please call me +1 202-555-0123",
            ),
        )
        assert reveal(ticket.phone) == "+12025550123" and ticket.consent == "yes"
        assert db.query(CommentCase).count() == 1
        assert db.query(Customer).one().consent == "yes"


def test_interrupted_dm_no_resend(monkeypatch):
    from app.workers import jobs
    from app.services import comment_intake
    from app.models import Message

    monkeypatch.setattr(comment_intake, "DEMO", False)
    monkeypatch.setattr(comment_intake.eng, "automatic_block", lambda *a, **kw: "")
    send("Bad product", apology=True)
    with Session.begin() as db:
        j = db.query(Job).one()
        j.state = "Running"
        j.updated = jobs.api.later(-900)
    jobs.recover_private()
    with Session() as db:
        assert db.query(Job).one().state == "Review"
        assert db.query(Message).filter_by(sender="AI").one().status == "Review"


@pytest.mark.parametrize("hidden", [True, False])
def test_meta_deletion_requires_readback(monkeypatch, hidden):
    from app.integrations import social
    from app.models import Comment, Review, Message
    import httpx

    send("Spam")
    monkeypatch.setattr(social, "DEMO", False)
    monkeypatch.setattr(social, "approved", lambda _: True)
    monkeypatch.setattr(social, "token", lambda a: "")
    writes = []

    def delete(method, *args, **kwargs):
        writes.append(method)
        return httpx.Response(200, json={"success": True})

    monkeypatch.setattr(social, "request", delete)
    with Session() as db:
        comment = db.query(Comment).one()
        message = db.get(Message, comment.message)
        author = db.query(Customer).one().external
        original = message.body

        def graph(a, key, **kw):
            if key == "media":
                return {"id": key, "owner": {"id": a.external}}
            if key == "media/comments":
                return {"data": [] if hidden or writes else [{"id": "1"}]}
            return {
                "id": "1",
                "media": {"id": "media"},
                "text": "Spam",
                "from": {"id": author},
                "hidden": hidden,
            }

        monkeypatch.setattr(social, "graph", graph)
        monkeypatch.setattr(
            httpx,
            "get",
            lambda *a, **kw: httpx.Response(
                400, json={"error": {"code": 100, "error_subcode": 33}}
            ),
        )
        with pytest.raises(social.ProviderError):
            social.moderate(db, Review(action="Delete", authorized=False), comment)
        assert not writes
        review = Review(action="Delete", authorized=True)
        assert social.moderate(db, review, comment) == "Deleted"
        assert (
            writes == ["DELETE"]
            and "success=true" in review.result
            and message.body == original
        )
        assert reveal(original) == "Spam"


def test_hidden_comment_absent_from_list_is_not_deletion(monkeypatch):
    from app.integrations import social
    from app.models import Comment, Review
    import httpx

    send("Spam")
    monkeypatch.setattr(social, "DEMO", False)
    monkeypatch.setattr(social, "approved", lambda _: True)
    monkeypatch.setattr(social, "token", lambda a: "")
    with Session() as db:
        author = db.query(Customer).one().external
        c = db.query(Comment).one()
        monkeypatch.setattr(
            social,
            "graph",
            lambda a, key, **k: {
                "id": key,
                "owner": {"id": a.external},
                "media": {"id": "media"},
                "text": "Spam",
                "from": {"id": author},
                "hidden": True,
            },
        )
        monkeypatch.setattr(
            social,
            "request",
            lambda *a, **kw: httpx.Response(200, json={"success": True}),
        )
        monkeypatch.setattr(
            httpx, "get", lambda *a, **kw: httpx.Response(200, json={"id": "1"})
        )
        with pytest.raises(social.Unknown):
            social.moderate(db, Review(action="Delete", authorized=True), c)


@pytest.mark.parametrize(
    "text,phrase",
    [
        ("उत्पादन तुटले आहे", "दिलगीर"),
        ("प्रोडक्ट खराब है", "माफ़ी"),
        ("Product kharab hai", "maafi"),
        ("Product arrived broken", "sincerely apologize"),
    ],
)
def test_complaint_no_public_reply(text, phrase):
    from app.models import Message, Comment

    send(text, manual=False, apology=True)
    with Session() as db:
        msg = db.query(Message).filter_by(sender="AI").one()
        assert msg.kind == "Private reply" and phrase in reveal(msg.body)
        assert db.query(Comment).one().status == "Review"


def test_legacy_complaint_phone_alone_is_not_permission():
    from app.core.config import seal
    from app.models import Message

    send("Product arrived damaged", apology=True)
    with Session.begin() as db:
        ticket = db.query(CommentCase).one()
        dm = db.get(Message, ticket.private_message)
        dm.body = seal("Please share your mobile number and confirm if we may arrange a callback from our support team.")
        dm.decision = None
        dm.status = "Delivery Verified"
        dm.external = "private-id"
        account = db.query(Account).filter_by(platform="Instagram").one()
        process(
            db, account, Incoming(kind="DM", event="number", text="+1 202-555-0123")
        )
        assert reveal(ticket.phone) == "+12025550123"
        assert ticket.consent == "unknown"
        assert not db.query(Lead).count()
        prompt = db.query(Message).filter_by(sender="AI", kind="DM").one()
        prompt.status = "Sent"
        prompt.external = "ask"
        process(db, account, Incoming(kind="DM", event="yes", text="Yes"))
        assert ticket.consent == "yes"
        assert ticket.context["consentEvent"]


@pytest.mark.parametrize("state,expected", [("Queued", "Queued"), ("Sending", "Draft")])
def test_interrupted_apology_cooldown(monkeypatch, state, expected):
    from app.models import Message
    from app.services import comment_intake
    from app.workers import jobs

    monkeypatch.setattr(comment_intake, "DEMO", False)
    monkeypatch.setattr(comment_intake.eng, "automatic_block", lambda *a, **kw: "")
    send("Bad product", apology=True)
    with Session.begin() as db:
        job = db.query(Job).one()
        job.state = "Running"
        db.get(Message, job.target).status = state
        jobs.recover(db, job)
    send("My parcel arrived damaged", "fresh", apology=True)
    with Session() as db:
        original, fresh = (
            db.query(Message).filter_by(sender="AI").order_by(Message.id).all()
        )
        assert original.status == "Review" and not original.external
        assert fresh.status == expected
        assert fresh.kind == "Private reply"
        assert (
            reveal(fresh.body)
            == "Hi! We noticed your recent comment on our post. We sincerely apologize for the inconvenience caused. We would like to resolve your concern.\n\nFor a callback, we’ll share your name, number and inquiry with our Complaints team via WhatsApp. If you agree, send your mobile number here privately.\n\n– Team Shoption"
        )


@pytest.mark.parametrize("confidence,expected", [(0.95, 1), (0.85, 0)])
def test_configured_spam_hide(monkeypatch, confidence, expected):
    from app.services import comment_intake
    from app.agents import workflow
    from app.schemas import Decision

    model = Decision(
        language="English",
        intent="General Support",
        style="neutral",
        department="General Support",
        sentiment="neutral",
        moderation_category="Spam",
        moderation_action="hide",
        confidence=confidence,
        requires_contact=False,
        contact_available=False,
        product="",
        customer_reply="",
        query_summary="spam",
        next_action="review",
    )
    monkeypatch.setattr(workflow.provider, "analyze", lambda *a: model)
    monkeypatch.setattr(comment_intake, "approved", lambda action: action == "moderate")
    with Session.begin() as db:
        cfg = db.get(Settings, 1)
        cfg.auto_hide = cfg.automation = True
    send("Buy followers for free money right now", manual=False, hide=True)
    with Session() as db:
        assert db.query(Job).filter_by(kind="moderate").count() == expected
        assert not db.query(Job).filter_by(kind="reply").count()


@pytest.mark.parametrize("platform", ["Instagram", "Facebook"])
def test_automatic_deletion_requires_accepted_apology(monkeypatch, platform):
    from app.models import Comment, Message, Review
    from app.services import engagement
    from app.agents import workflow
    from app.schemas import Decision

    model = Decision(
        language="English",
        intent="General Support",
        style="neutral",
        department="General Support",
        sentiment="neutral",
        moderation_category="Spam",
        moderation_action="hide",
        confidence=0.96,
        requires_contact=False,
        contact_available=False,
        product="",
        customer_reply="",
        query_summary="spam",
        next_action="review",
    )
    monkeypatch.setattr(workflow.provider, "analyze", lambda *a: model)
    monkeypatch.setattr(engagement, "approved", lambda _: True)
    with Session.begin() as db:
        cfg = db.get(Settings, 1)
        cfg.auto_hide = cfg.automation = cfg.private = True
    opts = dict(
        apology=True,
        manual=False,
        hide=True,
        deleteViolations=True,
        deleteSince="2020",
        deleteCategories=["Spam"],
    )
    send("Buy followers for free money right now", platform=platform, **opts)
    with Session.begin() as db:
        cfg = db.get(Settings, 1)
        case = db.query(CommentCase).one()
        assert case.kind == "Complaint" and case.category == "Spam"
        dm = db.get(Message, case.private_message)
        assert (
            dm.kind == "Private reply"
            and db.query(Message).filter_by(sender="AI").count() == 1
        )
        assert not db.query(Review).filter_by(action="Hide").count()
        dm.status = "Sent"
        engagement.queue_violation_delete(db, dm)
        assert not db.query(Job).filter_by(kind="moderate").count()
        dm.external = "accepted"
        for changes in (
            {"deleteViolations": False},
            {"deleteCategories": ["Scam"]},
            {"deleteSince": "2099"},
            {"manual": True},
        ):
            cfg.comment_policy = {**cfg.comment_policy, **opts, **changes}
            engagement.queue_violation_delete(db, dm)
            assert not db.query(Job).filter_by(kind="moderate").count()
        cfg.comment_policy = {**cfg.comment_policy, **opts}
        engagement.queue_violation_delete(db, dm)
        engagement.queue_violation_delete(db, dm)
        assert (
            db.query(Review).filter_by(action="Delete").one().actor
            == "Violation policy"
        )
        assert db.query(Job).filter_by(kind="moderate").count() == 1
        assert db.query(Comment).one().status == "Queued"


def test_admin_deletion_policy(client):
    opts = dict(enabled=True, manual=False, deleteViolations=True)
    assert client.post("/comment-policy", json=opts).status_code == 422
    for category in ("Damage", "Quality", "Negative feedback", "Refund"):
        assert (
            client.post(
                "/comment-policy", json={**opts, "deleteCategories": [category]}
            ).status_code
            == 422
        )
    p = client.post(
        "/comment-policy",
        json={**opts, "deleteCategories": ["Spam"], "deleteSince": "2000"},
    ).json()["policy"]
    assert p["deleteSince"] > "2000"
    assert (
        client.post("/comment-policy", json={**p, "deleteViolations": False}).json()[
            "policy"
        ]["deleteSince"]
        == ""
    )


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Bad product. Please delete my comment.", 1),
        ("Bad product", 0),
        ("Product arrived damaged. Please delete my comment.", 0),
        ("Refund please. Please delete my comment.", 0),
    ],
)
def test_feedback_policy_is_scoped(monkeypatch, text, expected):
    from app.services import engagement
    from app.models import Message

    monkeypatch.setattr(engagement, "approved", lambda _: True)
    with Session.begin() as db:
        cfg = db.get(Settings, 1)
        cfg.auto_hide = cfg.automation = cfg.private = True
        cfg.comment_policy = Policy(
            enabled=True,
            apology=True,
            manual=False,
            deleteViolations=True,
            deleteCategories=["Negative product feedback"],
            deleteSince="2020",
            feedbackScope="123",
        ).model_dump()
        a = db.query(Account).filter_by(platform="Instagram").one()
        process(db, a, Incoming(text=text, event="event", post="123"))
        case = db.query(CommentCase).one()
        dm = db.get(Message, case.private_message)
        dm.external = "confirmed"
        dm.status = "Delivery Verified"
        engagement.queue_violation_delete(db, dm)
        assert db.query(Job).filter_by(kind="moderate").count() == expected


def test_disposable_scope_is_one_shot(monkeypatch):
    from app.services import engagement, comment_intake
    from app.models import Message

    monkeypatch.setattr(engagement, "approved", lambda _: True)
    monkeypatch.setattr(engagement, "automatic_block", lambda *a, **k: "")
    monkeypatch.setattr(comment_intake, "DEMO", False)
    text = "Bad product. Disposable test. Please delete my comment."
    with Session.begin() as db:
        cfg = db.get(Settings, 1)
        cfg.auto_hide = cfg.automation = cfg.private = True
        cfg.comment_policy = Policy(
            enabled=True,
            apology=True,
            manual=False,
            deleteViolations=True,
            deleteCategories=["Negative product feedback"],
            deleteSince="2020",
            feedbackScope="123",
        ).model_dump()
        a = db.query(Account).filter_by(platform="Instagram").one()
        process(db, a, Incoming(text="Arrived damaged", event="prior", post="123"))
        prior = db.query(Message).filter_by(kind="Private reply").one()
        prior.status = "Delivery Verified"
        prior.external = "original"
        cfg.comment_policy = {
            **cfg.comment_policy,
            "feedbackTrial": {
                "text": text,
                "until": "2099",
                "thread": prior.thread,
                "post": "123",
                "cooldownException": True,
            },
        }
        for event, body in (
            ("wrong", "Bad product. Please delete my comment."),
            ("new", text),
            ("repeat", text),
        ):
            process(db, a, Incoming(text=body, event=event, post="123"))
        eligible = [c for c in db.query(CommentCase) if c.context.get("trialSince")]
        assert len(eligible) == 1
        dm = db.get(Message, eligible[0].private_message)
        assert (
            dm.status == "Queued"
            and db.query(Message)
            .filter_by(sender="Customer", event=dm.event)
            .one()
            .external
            == "new"
        )
        dm.external = "test"
        dm.status = "Delivery Verified"
        engagement.queue_violation_delete(db, dm)
        assert db.query(Job).filter_by(kind="moderate").count() == 1


def test_disclosed_complaint_callback():
    from app.models import Message

    send("Product arrived damaged", apology=True)
    with Session.begin() as db:
        ticket = db.query(CommentCase).one()
        dm = db.get(Message, ticket.private_message)
        dm.status, dm.external = "Sent", "private-receipt"
        account = db.query(Account).filter_by(platform="Instagram").one()
        result = process(db, account, Incoming(kind="DM", text="+1 202-555-0123"))
        assert result["lead"] and ticket.consent == "yes"
        assert db.get(Lead, ticket.lead).capture["requestId"] == dm.id
