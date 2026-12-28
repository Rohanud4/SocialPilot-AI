"""Fail closed on unverified channels. Trial and regular sends use the same worker."""

import re
import secrets

from app.core.config import approved, reveal
from app.integrations import social
from app.models import Account, Audit, Message, ReplyChannel, Settings, now
from app.services.security import add, require


def channels(a):
    return (
        ("Comment", "DM")
        if a.platform in ("Instagram", "Facebook")
        else ("Comment",)
        if a.platform == "YouTube"
        else ()
    )


def channel(db, a, kind):
    return db.query(ReplyChannel).filter_by(account=a.id, kind=kind).first()


FIRST_ELIGIBLE = "first-eligible"


def arm(db, a, kind, *, first_eligible=False):
    require(
        kind in channels(a)
        and not a.demo
        and a.status == "Connected"
        and approved("reply"),
        "Connect the account and enable live replies",
        409,
    )
    row = channel(db, a, kind) or add(db, ReplyChannel(account=a.id, kind=kind))
    require(
        not row.enabled and not row.verified, "This channel is already verified", 409
    )
    if row.test_event:
        require(
            not db.query(Message)
            .filter(
                Message.event == row.test_event,
                Message.sender == "AI",
                Message.status.in_(
                    ["AI Generated", "Queued", "Sending", "Sent", "Review"]
                ),
            )
            .first(),
            "Check the previous reply before testing again",
            409,
        )
    row.test_text = (
        (
            "Great video, thank you!"
            if a.platform == "YouTube"
            else "Product acha hai!"
            if kind == "DM"
            else "What is the price?"
        )
        + " SP-"
        + secrets.token_hex(4)
    )
    row.since = now()
    row.deadline = social.later(86400)
    row.test_event = None
    row.result = "Awaiting test"
    if first_eligible:
        row.test_text = FIRST_ELIGIBLE
        row.deadline = ""
        row.result = "Waiting for first eligible customer reply"
    return row


CODE = re.compile(r"(?<!\w)SP-[0-9a-f]{8}(?!\w)", re.IGNORECASE)


def test_code_matches(row, text):
    # Reject multiple, embedded or wrong-channel codes. Punctuation is irrelevant.
    codes = CODE.findall(text)
    return bool(
        row
        and row.test_text
        and len(codes) == 1
        and [codes[0].lower()] == CODE.findall(row.test_text.lower())
    )


def analysis_text(row, text):
    clean = CODE.sub("", text).strip()
    if not re.search(r"\w", clean) and test_code_matches(row, text):
        return CODE.sub("", row.test_text).strip()
    return clean or text


def trial_open(row):
    return bool(
        row
        and row.test_text
        and (row.test_text == FIRST_ELIGIBLE or (row.deadline and row.deadline > now()))
    )


def matches(row, src):
    return bool(
        trial_open(row)
        and src.source_time
        and row.since <= src.source_time
        and (
            (
                src.kind == row.kind
                and bool(reveal(src.body).strip())
                and not CODE.search(reveal(src.body))
            )
            if row.test_text == FIRST_ELIGIBLE
            else test_code_matches(row, reveal(src.body))
        )
        and row.test_event in (None, src.event)
    )


def permitted(db, a, src, kind):
    cfg = db.get(Settings, 1)
    if not cfg.automation:
        return False
    if kind == "Private reply":
        dm = channel(db, a, "DM")
        public = channel(db, a, "Comment")
        return bool(
            (
                bool(
                    (cfg.comment_policy or {}).get("callbackDM")
                    and (cfg.comment_policy or {}).get("enabled")
                )
                if (src.decision or {}).get("callbackAck")
                else cfg.private
            )
            and all(
                r and r.enabled and r.verified and src.source_time >= r.since
                for r in (dm, public)
            )
        )
    row = channel(db, a, kind)
    if not row or not src.source_time:
        return False
    if matches(row, src):
        return True
    return bool(
        row.enabled
        and row.verified
        and src.source_time >= row.since
        and not CODE.search(reveal(src.body))
    )


def claim(db, a, src):
    row = channel(db, a, src.kind)
    if not permitted(db, a, src, src.kind):
        return False
    if matches(row, src):
        from sqlalchemy import update

        return bool(
            db.execute(
                update(ReplyChannel)
                .where(
                    ReplyChannel.id == row.id,
                    ReplyChannel.test_event.is_(None),
                    ReplyChannel.test_text == row.test_text,
                )
                .values(test_event=src.event, result="Testing")
            ).rowcount
        )
    return True


def outcome(db, msg, verified, detail):
    from app.services.engagement import context

    _, _, a = context(db, msg)
    row = channel(db, a, msg.kind)
    if msg.sender != "AI" or not row:
        return
    if row.test_event == msg.event:
        if verified:
            row.verified = now()
            row.since = row.verified
            row.enabled = bool(
                db.get(Settings, 1).automation
                and trial_open(row)
                and db.get(Settings, 1).enabled
            )
            row.test_text = ""
            row.result = (
                "Page reply confirmed"
                if a.platform == "Facebook" and msg.kind == "Comment"
                else "Delivery verified"
            )
        else:
            row.enabled = False
            row.result = detail
    elif (
        not verified
        and row.enabled
        and msg.error != "Private contact collection paused or declined."
    ):
        # Quarantine uncertain sends individually on verified channels.
        if not (
            (
                a.platform == "YouTube"
                or (
                    a.platform == "Instagram"
                    and msg.kind == "Comment"
                    and (detail == "Review" or (detail == "Verification failed" and msg.external))
                )
            )
            and row.verified
            and (
                detail == "Review"
                or detail == "Verification failed"
                or (msg.error or "").startswith("YouTube quota exhausted")
                or msg.error
                in {
                    "YouTube rate limit",
                    "YouTube read interrupted",
                    "YouTube read unavailable",
                    "Connection failed",
                }
            )
        ):
            row.enabled = False
        row.result = detail
    db.add(
        Audit(
            platform=a.platform,
            action="Automatic reply · " + detail,
            detail=f"{msg.kind} · message {msg.id}",
        )
    )


def status(db):
    out = []
    for a in db.query(Account).filter_by(demo=False).order_by(Account.id):
        for kind in channels(a):
            row = channel(db, a, kind)
            active = trial_open(row)
            out.append(
                dict(
                    account=a.id,
                    name=a.name,
                    platform=a.platform,
                    kind=kind,
                    enabled=bool(row and row.enabled),
                    verified=row.verified if row else "",
                    result=row.result
                    if row and (not row.test_text or active)
                    else "Test expired"
                    if row
                    else "Not tested",
                    firstEligible=bool(active and row.test_text == FIRST_ELIGIBLE),
                    test=row.test_text
                    if active and row.test_text != FIRST_ELIGIBLE
                    else "",
                    deadline=row.deadline
                    if active and row.test_text != FIRST_ELIGIBLE
                    else "",
                    synced=a.synced,
                    health=a.error
                    or (
                        "Authorization expired"
                        if a.expires and a.expires < now() and not a.refresh
                        else a.status
                    ),
                )
            )
    return out
