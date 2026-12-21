"""Isolated synthetic comments. No network writes or real contact data."""

import httpx
import pytest
from app.agents import workflow
from app.core import config
from app.integrations import social
from app.models import (
    Account,
    Comment,
    Customer,
    Job,
    Lead,
    Message,
    Notice,
    ReplyChannel,
    Review,
    Session,
    Settings,
    Thread,
    now,
)
from app.schemas import Incoming
from app.services import engagement
from app.services.security import add, public_number
from app.workers import jobs


@pytest.fixture
def channel(monkeypatch):
    for module in (config, workflow, engagement, jobs, social):
        monkeypatch.setattr(module, "DEMO", False)
    monkeypatch.setenv("ALLOW_REPLIES", "true")
    monkeypatch.setenv("ALLOW_MODERATION", "false")
    monkeypatch.setenv("ALLOW_MANUAL_MODERATION", "true")
    monkeypatch.setattr(
        social, "request", lambda *a, **k: pytest.fail("unexpected provider request")
    )
    with Session.begin() as db:
        a = db.query(Account).filter_by(platform="YouTube").one()
        a.demo = False
        a.token = config.seal("fixture")
        a.permissions = "https://www.googleapis.com/auth/youtube.force-ssl"
        ig = db.query(Account).filter_by(platform="Instagram").one()
        ig.demo = False
        ig.name = "official_example"
        ig.permissions = "instagram_manage_messages"
        db.get(Settings, 1).automation = True
        row = add(
            db,
            ReplyChannel(
                account=a.id,
                kind="Comment",
                verified=now(),
                enabled=True,
                since=social.later(-120),
            ),
        )
        yield db, a, row


def receive(channel, text, key="root"):
    db, a, _ = channel
    return workflow.process(
        db,
        a,
        Incoming(
            platform="YouTube",
            customer="external",
            kind="Comment",
            text=text,
            time=now(),
            event=key,
            post="video",
        ),
        youtube_meta={
            "youtubeRoot": "root",
            "youtubeThread": "thread",
            "canReply": True,
        },
    )


def test_normal_text_followup(channel):
    db, _, _ = channel
    receive(channel, "Price kya hai?")
    result = receive(channel, "Okay", "child")
    assert (
        result["decision"]["language"] == "Hinglish"
        and result["decision"]["intent"] == "Sales"
    )
    assert len({m.thread for m in db.query(Message)}) == 1
    assert db.query(Job).filter_by(kind="reply").count() == 2
    assert not db.query(Review).count()


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize(
    "text",
    [
        "+1 202-555-0123",
        "Price? Call +1 (202) 555-0123",
        "Broken product +1 202 555 0123",
    ],
)
def test_phone_handoff(channel, nested, text):
    db, _, _ = channel
    if nested:
        receive(channel, "Price kya hai?")
    key = "child" if nested else "root"
    r = receive(channel, text, key)
    assert not r["lead"]
    assert receive(channel, text, key) == {"duplicate": True}
    assert (
        not db.query(Customer).one().phone
        and db.query(Customer).one().consent == "unknown"
    )
    assert not db.query(Lead).count() and not db.query(Notice).count()
    m = db.query(Message).filter_by(external=key).one()
    assert m.decision["youtubeRoot"] == "root"
    assert db.query(Comment).filter_by(message=m.id).one().visibility == "Visible"
    assert (
        not db.query(Review).count()
        and not db.query(Job).filter_by(kind="moderate").count()
    )
    out = db.query(Message).filter_by(event=m.event, sender="AI").one()
    assert out.status == "AI Generated"
    body = config.reveal(out.body)
    assert (
        "Instagram" in body and "@official_example" in body and not public_number(body)
    )
    assert "555" not in str(m.decision)
    if "Broken" in text:
        assert m.intent == "Complaints"


def test_missing_source_does_not_pause_other_replies(channel, monkeypatch):
    db, a, row = channel
    receive(channel, "+1 202-555-0123")

    def vanished(method, url, *args, **kwargs):
        assert method == "GET" and url.endswith("/comments")
        return httpx.Response(200, json={"items": []})

    monkeypatch.setattr(social, "request", vanished)
    job = db.query(Job).one()
    jobs.finish(db, job)
    assert job.state == "Failed" and row.enabled and "No reply sent" in job.error
    assert db.query(Message).filter_by(sender="Customer").count() == 1
    assert not db.query(Review).count()


@pytest.mark.parametrize(
    "action,authorized", [("Hide", False), ("Delete", True), ("Reject", True)]
)
def test_adapter_denies_destructive_or_automatic_action(
    channel, action, authorized, monkeypatch
):
    db, _, _ = channel
    receive(channel, "Bad product")
    c = db.query(Comment).one()
    monkeypatch.setenv("ALLOW_MODERATION", "true")
    with pytest.raises(social.ProviderError, match="manual"):
        social.moderate(db, Review(action=action, authorized=authorized), c)


def test_outbound_number_guard(channel):
    db, _, _ = channel
    receive(channel, "How much?")
    m = db.query(Message).filter_by(sender="AI").one()
    m.body = config.seal("Call +1 202-555-0123")
    with pytest.raises(social.ProviderError, match="Phone numbers"):
        social.reply(db, m)


def test_private_destination_unavailable(channel):
    db, _, _ = channel
    db.query(Account).filter_by(platform="Instagram").one().status = "Disconnected"
    receive(channel, "+1 202-555-0123")
    assert db.query(Message).one().status == "Review"
    assert not db.query(Job).count()


def test_phone_cannot_reuse_prior_consent_for_a_public_lead(channel):
    db, _, _ = channel
    receive(channel, "Price kya hai?")
    th = db.query(Thread).one()
    original = th.query
    customer = db.query(Customer).one()
    customer.consent = "yes"
    customer.phone = config.seal("+12025550124")
    result = receive(channel, "Call me +1 202-555-0123", "child")
    assert not result["lead"] and not db.query(Notice).count()
    assert config.reveal(customer.phone) == "+12025550124" and th.query == original


def test_moderation_worker_disabled_for_policy_jobs(channel, monkeypatch):
    db, _, _ = channel
    receive(channel, "Product is broken")
    c = db.query(Comment).one()
    r = add(db, Review(comment=c.id, actor="Policy", action="Hide", authorized=False))
    job = add(db, Job(kind="moderate", target=r.id, state="Running"))
    jobs.finish(db, job)
    assert job.state == "Failed" and c.visibility == "Visible"
    assert not db.get(Settings, 1).auto_hide and not config.approved("moderate")


@pytest.fixture
def inbox(channel, monkeypatch):
    from app.services import collection, notification

    db, _, _ = channel
    monkeypatch.setattr(collection, "DEMO", False)
    monkeypatch.setattr(notification, "DEMO", False)
    monkeypatch.setenv("ALLOW_WHATSAPP", "false")
    ig = db.query(Account).filter_by(platform="Instagram").one()
    ig.token = config.seal("fixture")
    add(
        db,
        ReplyChannel(
            account=ig.id,
            kind="DM",
            verified=now(),
            enabled=True,
            since=social.later(-120),
        ),
    )

    def dm(text, key, delivered=True):
        result = workflow.process(
            db,
            ig,
            Incoming(
                platform="Instagram",
                customer="external",
                kind="DM",
                text=text,
                time=now(),
                event=key,
            ),
        )
        if delivered and not result.get("duplicate"):
            out = (
                db.query(Message)
                .filter_by(sender="AI", kind="DM")
                .order_by(Message.id.desc())
                .first()
            )
            assert out.status == "AI Generated", out.error
            # Isolated receipt fixture. Only a delivered prompt can collect consent.
            out.status = "Delivery Verified"
            db.flush()
        return result

    return dm


@pytest.mark.parametrize(
    "query,lang,yes",
    [
        ("Price?", "English", "yes"),
        ("Price kya hai?", "Hinglish", "haan"),
        ("कीमत क्या है?", "Hindi", "हाँ"),
        ("किंमत किती आहे?", "Marathi", "हो"),
    ],
)
def test_youtube_to_private_sales(channel, inbox, query, lang, yes):
    db, _, _ = channel
    first = receive(channel, query)["decision"]
    assert first["language"] == lang
    assert "Instagram DM @official_example" in first["customer_reply"]
    assert "YouTube" in first["customer_reply"]
    assert not db.query(Lead).count()
    d = inbox("YouTube: " + query, "ig1")["decision"]
    assert d["language"] == lang and d["requires_contact"]
    assert not inbox("+1 202-555-0123", "ig2")["lead"]
    assert not db.query(Lead).count()
    result = inbox(yes, "ig3")
    assert result["lead"] and result["decision"]["department"] == "Sales"
    assert inbox(yes, "ig3") == {"duplicate": True}
    assert inbox(query, "ig4", False)["lead"] == result["lead"]
    lead = db.query(Lead).one()
    assert "YouTube (customer reported)" in lead.summary
    assert db.query(Customer).count() == 2
    c = db.get(Customer, db.get(Thread, lead.thread).customer)
    assert (
        c.consent == "yes"
        and config.reveal(c.phone) == "+12025550123"
        and "202555" not in c.phone
    )
    assert not db.query(Customer).filter(Customer.id != c.id).one().phone
    assert db.query(Notice).one().status == "Pending"
    assert db.query(Job).filter_by(kind="notify").one().state == "Pending"
    with pytest.raises(social.ProviderError, match="locked"):
        social.notify(db, db.query(Notice).one())


def test_youtube_topics(channel):
    replies = [
        receive(channel, text, key)["decision"]["customer_reply"]
        for key, text in [
            ("root", "Price?"),
            ("a", "Any stock?"),
            ("b", "What about delivery?"),
            ("c", "DM sent"),
        ]
    ]
    assert len(set(replies)) == 4
    assert (
        "stock" in replies[1]
        and "delivery" in replies[2]
        and "same private chat" in replies[3]
    )
    assert not channel[0].query(Lead).count()


def test_intro_and_decline(channel, inbox):
    db, _, _ = channel
    assert not inbox("From YouTube", "intro")["decision"]["requires_contact"]
    inbox("Price?", "topic")
    assert not inbox("+1 202-555-0123 or +1 202-555-0145", "multi")["lead"]
    assert not db.query(Customer).one().phone
    inbox("Do not call me +1 202-555-0123", "stop", False)
    assert db.query(Customer).one().consent == "no"
    assert not db.query(Customer).one().phone and not db.query(Lead).count()


def test_intro_to_complaints(channel, inbox):
    db, _, _ = channel
    inbox("From YouTube", "intro")
    inbox("Broken product", "topic")
    inbox("yes", "agreed")
    result = inbox("+1 202-555-0123", "phone")
    assert result["lead"] and result["decision"]["department"] == "Complaints"
    assert "YouTube (customer reported)" in db.query(Lead).one().summary


@pytest.mark.parametrize(
    "body",
    ["Share your phone number here", "Apna number bhejo", "नंबर भेजें", "क्रमांक पाठवा"],
)
def test_public_solicitation_is_blocked_before_dispatch(channel, body):
    db, _, _ = channel
    receive(channel, "How much?")
    m = db.query(Message).filter_by(sender="AI").one()
    m.body = config.seal(body)
    with pytest.raises(social.ProviderError, match="Do not request"):
        social.reply(db, m)


def test_unavailable_ig_sales(channel):
    db, _, _ = channel
    db.query(Account).filter_by(platform="Instagram").one().status = "Disconnected"
    receive(channel, "How much?")
    assert db.query(Message).one().status == "Review"
    assert not db.query(Job).count()


def test_incomplete_whatsapp_config_stays_pending(channel, inbox, monkeypatch):
    db, _, _ = channel
    monkeypatch.setenv("ALLOW_WHATSAPP", "true")
    monkeypatch.delenv("WHATSAPP_BUSINESS_ACCOUNT_ID", raising=False)
    inbox("YouTube: Price?", "q")
    inbox("yes", "confirm")
    assert inbox("+1 202-555-0123", "num")["lead"]
    n = db.query(Notice).one()
    assert "Missing WhatsApp business account" in n.error and n.status == "Pending"
    assert db.query(Job).filter_by(kind="notify").one().state == "Pending"


@pytest.mark.parametrize(
    "text,language",
    [
        ("ptrice", "English"),
        ("PRC?", "English"),
        ("prcie kya hai", "Hinglish"),
        ("kimat", "Hinglish"),
        ("कीमत", "Hindi"),
        ("किंमत", "Marathi"),
    ],
)
def test_price_fallback_with_quota_error(channel, monkeypatch, text, language, caplog):
    def limited(*args):
        raise httpx.HTTPStatusError(
            "secret test payload",
            request=httpx.Request("POST", "https://example.org"),
            response=httpx.Response(429),
        )

    monkeypatch.setattr(workflow.provider, "analyze", limited)
    with caplog.at_level("INFO", logger="uvicorn.error"):
        result = receive(channel, text)
    assert "http=429" in caplog.text and "secret test payload" not in caplog.text
    assert (
        result["decision"]["intent"] == "Sales"
        and result["decision"]["language"] == language
    )
    assert "Instagram DM @official_example" in result["decision"]["customer_reply"]
    db = channel[0]
    assert (
        config.reveal(db.query(Message).filter_by(sender="Customer").one().body) == text
    )
    assert db.query(Job).filter_by(kind="reply").count() == 1
    assert not result["lead"]


def test_identical_price_copy_new_root_and_event_replay(channel):
    db, a, _ = channel
    receive(channel, "Price?")
    e = Incoming(
        platform="YouTube",
        customer="external",
        kind="Comment",
        text="ptrice",
        time=now(),
        event="another",
        post="newvideo",
    )

    def turn():
        return workflow.process(
            db,
            a,
            e,
            youtube_meta={
                "youtubeRoot": e.event,
                "youtubeThread": "next",
                "canReply": True,
            },
        )

    assert turn()["decision"]["intent"] == "Sales"
    assert turn() == {"duplicate": True}
    assert db.query(Job).filter_by(kind="reply").count() == 2


def test_complete_inline_and_partial_replies(channel, monkeypatch):
    from app.integrations import sync

    db, a, _ = channel
    calls = []

    def item(key, parent=None):
        return {
            "id": key,
            "snippet": {
                "parentId": parent,
                "authorChannelId": {"value": "other"},
                "textDisplay": "price",
                "publishedAt": now(),
            },
        }

    def pages(account, path, **params):
        calls.append(path)
        if path == "comments":
            return [item("b", "two"), item("c", "two")]
        return [
            {
                "snippet": {"topLevelComment": item(root), "totalReplyCount": total},
                "replies": {"comments": [item(child, root)]},
            }
            for root, total, child in [("one", 1, "a"), ("two", 2, "b")]
        ]

    monkeypatch.setattr(sync, "youtube_pages", pages)
    assert [v["event"] for v in sync.youtube(a)] == ["one", "a", "two", "b", "c"]
    assert calls == ["commentThreads", "comments"]


def test_active_poll_due_after_one_minute(channel, monkeypatch):
    db, a, _ = channel
    a.poll_cursor = social.later(-65)
    db.flush()
    # Use the same isolated transaction for the scheduler visibility check.
    from contextlib import nullcontext

    monkeypatch.setattr(jobs, "Session", lambda: nullcontext(db))
    called = []
    monkeypatch.setattr(jobs, "poll", lambda ids: called.append(a.id in ids))
    jobs.poll_if_due()
    a.poll_cursor = social.later(-10)
    db.flush()
    jobs.poll_if_due()
    assert called == [True]


def test_fast_poll_then_adaptive_and_backoff(monkeypatch):
    p = jobs.pacing
    monkeypatch.setattr(p, "test_ends", 0)
    monkeypatch.setenv("YOUTUBE_LIST_READS_PER_DAY", "3000")
    monkeypatch.setenv("YOUTUBE_TEST_INTERVAL_SECONDS", "12")
    state = p.Pace()
    assert state.delay(1, True, True) == 12
    assert state.delay(1, True) == 30
    for i in range(20):
        state.success(now(), 1, False)
    assert state.delay(1, True) == 120
    state.success(now(), 5, True)
    assert state.delay(1, True) >= 144 and state.delay(2, True) >= 288
    assert state.failed(social.Wait("connection failed")) == 15
    assert state.failed(social.Wait("connection failed")) == 30
    assert state.failed(social.Wait("YouTube rate limit")) >= 60
    assert state.failed(social.ProviderError("YouTube quota exhausted")) >= 3600
    state.success(now(), 1, True)
    assert state.retry_at == state.failures == 0


def test_youtube_retry_after_and_uncertain_write(monkeypatch):
    monkeypatch.setattr(
        httpx,
        "request",
        lambda *args, **kw: httpx.Response(429, headers={"retry-after": "180"}),
    )
    with pytest.raises(social.Wait) as e:
        social.request("GET", social.YT + "commentThreads")
    assert e.value.retry_after == 180
    monkeypatch.setattr(httpx, "request", lambda *args, **kw: httpx.Response(503))
    with pytest.raises(social.Wait):
        social.request("GET", social.YT + "comments")
    with pytest.raises(social.Unknown):
        social.request("POST", social.YT + "comments")


def test_uncertain_reply_isolated_without_reposting(channel, monkeypatch):
    db, a, row = channel
    receive(channel, "price kya hai")
    calls = []

    def uncertain(*args, **kwargs):
        calls.append(1)
        raise social.Unknown("transport interrupted")

    monkeypatch.setattr(social, "reply", uncertain)
    job = db.query(Job).filter_by(kind="reply").one()
    jobs.finish(db, job)
    assert job.state == "Review" and row.enabled
    assert receive(channel, "price kya hai") == {"duplicate": True}
    assert calls == [1] and db.query(Job).filter_by(kind="reply").count() == 1


def test_contextual_followups(channel):
    turns = [
        receive(channel, t, k)["decision"]["customer_reply"]
        for k, t in [
            ("root", "price kya hai"),
            ("a", "warranty kitni hai"),
            ("b", "bulk price?"),
            ("c", "prce?"),
        ]
    ]
    assert len(set(turns)) == 4 and "warranty" in turns[1] and "Bulk" in turns[2]
    assert all("@official_example" in t and not public_number(t) for t in turns)


def test_trial_marker_does_not_exempt_real_number(channel):
    db, _, row = channel
    row.enabled = False
    row.test_text = "Great video, thank you! SP-12345678"
    row.deadline = social.later(60)
    result = receive(channel, "SP-12345678 +1 202-555-0123")
    assert "privacy" in result["decision"]["customer_reply"]
    assert not public_number(result["decision"]["customer_reply"])
    assert not db.query(Customer).one().phone
    assert not result["lead"]
