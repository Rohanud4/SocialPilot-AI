"""Exercise authorization and persistence only. No external writes or fake confirmations."""

import pytest
from app.agents import workflow
from app.core import config
from app.integrations import social
from app.models import Account, Job, Message, Settings, Thread, Session, now
from app.services import engagement, automation
from app.schemas import Incoming


def test_interrupted_instagram_comment_isolated_from_verified_channel():
    from app.models import Customer, ReplyChannel
    from app.workers.jobs import recover

    with Session.begin() as db:
        account = db.query(Account).filter_by(platform="Instagram").one()
        customer = Customer(account=account.id, external="comment-author")
        db.add(customer)
        db.flush()
        thread = Thread(customer=customer.id)
        db.add(thread)
        db.flush()
        channel = ReplyChannel(account=account.id, kind="Comment", enabled=True, verified=now())
        msg = Message(thread=thread.id, kind="Comment", sender="AI", status="Sending", reply_key="unique")
        db.add_all([channel, msg])
        db.flush()
        channel.test_event = -1
        job = Job(kind="reply", target=msg.id, state="Running")
        recover(db, job)
        assert job.state == msg.status == "Review"
        assert channel.enabled and msg.reply_key == "unique"


@pytest.mark.parametrize(
    ("platform", "kind"),
    [
        ("Instagram", "Comment"),
        ("Instagram", "DM"),
        ("Facebook", "Comment"),
        ("Facebook", "DM"),
        ("YouTube", "Comment"),
    ],
)
def test_new_event_only(monkeypatch, platform, kind):
    with Session.begin() as db:
        a = db.query(Account).filter_by(platform=platform).one()
        a.demo = False
        a.permissions = "instagram_manage_comments instagram_manage_messages pages_manage_engagement pages_messaging https://www.googleapis.com/auth/youtube.force-ssl"
        for module in (config, workflow, engagement):
            monkeypatch.setattr(module, "DEMO", False)
        monkeypatch.setenv("ALLOW_REPLIES", "true")
        cfg = db.get(Settings, 1)
        cfg.automation = True
        if platform == "YouTube":
            # Numeric hex is valid. It must not turn a test into phone intake.
            monkeypatch.setattr(
                automation.secrets, "token_hex", lambda size: "12345678"
            )
        row = automation.arm(db, a, kind)

        def incoming(key, text, stamp):
            return workflow.process(
                db,
                a,
                Incoming(
                    customer="external-" + key,
                    event=key,
                    text=text,
                    post="111_123",
                    kind=kind,
                    platform=platform,
                    time=stamp,
                ),
            )

        incoming("123_1", row.test_text, social.later(-30))
        incoming("123_2", "Good service", now())
        assert not db.query(Job).filter_by(kind="reply").count()
        assert (
            "SP code"
            in db.query(Message)
            .filter_by(sender="AI")
            .order_by(Message.id.desc())
            .first()
            .error
        )
        incoming("123_3", row.test_text.swapcase().replace("!", "?") + ".", now())
        job = db.query(Job).filter_by(kind="reply").one()
        out = db.get(Message, job.target)
        assert (
            out.status == "AI Generated"
            and out.reply_key
            and not out.external
            and not row.enabled
        )
        m = db.query(Message).filter_by(sender="Customer", event=out.event).one()
        assert engagement.automatic(db, m, kind)
        assert incoming(
            "123_3", row.test_text.swapcase().replace("!", "?") + ".", now()
        )["duplicate"]
        incoming("123_4", row.test_text, now())
        assert db.query(Job).filter_by(kind="reply").count() == 1
        thread = db.get(Thread, m.thread)
        thread.owner = "Human"
        assert not engagement.automatic(db, m, kind)
        thread.owner = "AI"
        cfg.automation = False
        assert not engagement.automatic(db, m, kind)
        assert not row.verified


def test_no_live_switch_in_demo(client):
    assert (
        client.post(
            "/automation", json={"action": "master", "enabled": True}
        ).status_code
        == 409
    )


@pytest.mark.parametrize(
    "text,expected",
    [
        ("What is the price? Sp-bbcdd963", True),
        ("Product acha hai? (sp-BBCDD963)!", True),
        ("SP-bbcdd963", True),
        ("SP-bbcdd963a", False),
        ("xSP-bbcdd963", False),
        ("SP-bbcdd963 SP-82cb04d1", False),
        ("What is the price?", False),
        ("SP-82cb04d1", False),
    ],
)
def test_single_diagnostic_marker(text, expected):
    from types import SimpleNamespace

    row = SimpleNamespace(test_text="What is the price? SP-bbcdd963")
    assert automation.test_code_matches(row, text) is expected
    if expected:
        assert "sp-" not in automation.analysis_text(row, text).lower()


def test_verified_channel_accepts_plain_messages_only():
    from app.models import ReplyChannel

    with Session.begin() as db:
        a = db.query(Account).filter_by(platform="Instagram").one()
        db.get(Settings, 1).automation = True
        row = ReplyChannel(
            account=a.id, kind="DM", enabled=True, verified=now(), since=now()
        )
        db.add(row)
        db.flush()
        src = Message(
            kind="DM", source_time=now(), body=config.seal("Product acha hai?")
        )
        assert automation.permitted(db, a, src, "DM")
        assert not automation.permitted(db, a, src, "Comment")
        src.body = config.seal("Product acha hai? Sp-82cb04d1")
        assert not automation.permitted(db, a, src, "DM")
        src.body = config.seal("What is the price?")
        src.source_time = social.later(-300)
        assert not automation.permitted(db, a, src, "DM")


@pytest.mark.parametrize(
    "platform,kind",
    [
        ("Instagram", "Comment"),
        ("Instagram", "DM"),
        ("YouTube", "Comment"),
        ("Facebook", "DM"),
    ],
)
def test_plain_live_first_event(monkeypatch, platform, kind):
    with Session.begin() as db:
        a = db.query(Account).filter_by(platform=platform).one()
        a.demo = False
        a.permissions = "instagram_manage_comments instagram_manage_messages pages_messaging https://www.googleapis.com/auth/youtube.force-ssl"
        for module in (config, workflow, engagement):
            monkeypatch.setattr(module, "DEMO", False)
        monkeypatch.setenv("ALLOW_REPLIES", "true")
        db.get(Settings, 1).automation = True
        row = automation.arm(db, a, kind, first_eligible=True)
        assert not row.deadline and automation.trial_open(row)

        def incoming(key, text, stamp):
            workflow.process(
                db,
                a,
                Incoming(
                    customer="external-" + key,
                    event=key,
                    text=text,
                    post="111_123",
                    kind=kind,
                    platform=a.platform,
                    time=stamp,
                ),
            )

        incoming("1", "Hello", social.later(-60))
        incoming("2", "SP-abcdef12", now())
        assert not db.query(Job).filter_by(kind="reply").count()
        incoming(
            "3",
            "What is the price?" if kind == "Comment" else "Product acha hai!",
            now(),
        )
        incoming("4", "Great product", now())
        job = db.query(Job).filter_by(kind="reply").one()
        out = db.get(Message, job.target)
        assert row.test_event == out.event and not row.enabled
        assert out.status == "AI Generated" and not out.external
        src = db.query(Message).filter_by(sender="Customer", event=out.event).one()
        assert not engagement.automatic_block(db, src, kind)
        db.get(Thread, src.thread).owner = "Human"
        assert engagement.automatic_block(db, src, kind)


def test_facebook_live_comment_scope(monkeypatch):
    from app.services import facebook_live as fb

    with Session.begin() as db:
        a = db.query(Account).filter_by(platform="Facebook").one()
        a.demo = False
        a.permissions = "pages_manage_engagement"
        for module in (config, workflow, engagement, fb):
            monkeypatch.setattr(module, "DEMO", False)
        monkeypatch.setenv("ALLOW_REPLIES", "true")
        db.get(Settings, 1).automation = True
        automation.arm(db, a, "Comment", first_eligible=True)
        item = dict(
            event="123_456",
            post="100_123",
            time=now(),
            text="Price?",
            hidden=False,
            capabilities=dict(can_comment=True, can_hide=True),
        )
        assert not fb.receive(db, a, dict(item, time=social.later(-7200)), "Comment")
        assert not fb.receive(db, a, dict(item, customer=a.external), "Comment")
        assert fb.receive(db, a, item, "Comment")
        assert not fb.receive(db, a, item, "Comment")
        job = db.query(Job).filter_by(kind="reply").one()
        assert "private message" in config.reveal(db.get(Message, job.target).body)
