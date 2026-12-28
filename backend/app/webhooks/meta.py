import hashlib
import hmac
import json
from collections import Counter
from datetime import datetime, timezone

from fastapi import Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.exc import IntegrityError

from app.agents.workflow import process
from app.core.config import DEMO, env, seal
from app.models import (
    Account,
    Audit,
    Comment,
    Delivery,
    Event,
    Job,
    Message,
    Notice,
    Session,
    now,
    queue,
)
from app.routes.api import api
from app.schemas import Incoming
from app.services.notification import delivery_error
from app.services.security import add, require


@api.get("/webhooks/meta")
@api.get("/webhooks/whatsapp")
def verify(request: Request):
    q = request.query_params
    require(
        not DEMO
        and env("META_VERIFY_TOKEN")
        and q.get("hub.mode") == "subscribe"
        and q.get("hub.challenge", "").strip()
        and hmac.compare_digest(
            q.get("hub.verify_token", "").encode(), env("META_VERIFY_TOKEN").encode()
        )
    )
    return PlainTextResponse(q.get("hub.challenge", ""))


def accept(db, a, who, text, event, kind, post="", stamp=0):
    uid = str(who.get("id", ""))
    if not uid or not text or not event or uid == a.external:
        return
    if (
        uid == a.page_id
        or db.query(Account).filter_by(external=uid, demo=False).first()
    ):
        return
    stamp = int(stamp or 0)
    time = datetime.fromtimestamp(
        stamp / (1000 if stamp > 10**11 else 1), timezone.utc
    ).isoformat()
    return process(
        db,
        a,
        Incoming(
            platform=a.platform,
            kind=kind,
            event=str(event),
            text=text,
            customer=uid,
            name=who.get("name") or who.get("username") or "",
            post=str(post),
            time=time,
        ),
    )


def receipt(db, entry, value, status):
    waba = env("WHATSAPP_BUSINESS_ACCOUNT_ID")
    sender = env("WHATSAPP_PHONE_NUMBER_ID")
    if waba and str(entry.get("id")) != waba:
        return
    if sender and str(value.get("metadata", {}).get("phone_number_id")) != sender:
        return
    mid, code = status.get("id"), status.get("status")
    if (
        not isinstance(mid, str)
        or not mid
        or code not in ("sent", "delivered", "read", "failed")
    ):
        return
    state = code.title()
    # One receipt per transition, even if Meta rebatches a webhook. Preserve
    # console-originated messages too, without storing recipients in logs.
    signature = hashlib.sha256(f"wa:{mid}:{state}".encode()).hexdigest()
    if db.query(Delivery).filter_by(signature=signature).first():
        return
    errors = status.get("errors") or []
    add(
        db,
        Delivery(
            signature=signature,
            source="WhatsApp " + state,
            payload=seal(
                json.dumps(
                    dict(
                        id=mid,
                        status=code,
                        timestamp=status.get("timestamp"),
                        errors=errors,
                    )
                )
            ),
        ),
    )
    from app.services.whatsapp import apply_status

    apply_status(db, mid, state, errors)
    notice = db.query(Notice).filter_by(external=mid).with_for_update().first()
    detail = f"Notice {notice.id}" if notice else "External message"
    failure = ""
    if state == "Failed":
        reasons = [delivery_error(e.get("code")) for e in errors if isinstance(e, dict)]
        failure = "Delivery failure " + (", ".join(reasons) or "without a code")
        detail += " · " + failure
    db.add(
        Audit(
            action="WhatsApp " + state,
            platform="WhatsApp",
            detail=detail,
            department=notice.department if notice else None,
        )
    )
    if not notice:
        return
    notice_status(db, notice, state, failure)


def notice_status(db, notice, state, failure):
    # Only positive delivery evidence can supersede a failed send.
    rank = {"Accepted": 0, "Sent": 1, "Failed": 2, "Delivered": 3, "Read": 4}
    if rank[state] <= rank.get(notice.status, 0):
        return
    notice.status, notice.error = state, failure
    job = db.query(Job).filter_by(key=f"notify:{notice.id}").first()
    if job:
        job.state, job.error = ("Failed" if failure else "Done"), failure


def reconcile_notice(db, notice):
    """A signed callback can reach the ingest worker before the POST returns."""
    for state in ("Sent", "Failed", "Delivered", "Read"):
        signature = hashlib.sha256(f"wa:{notice.external}:{state}".encode()).hexdigest()
        record = db.query(Delivery).filter_by(signature=signature).first()
        if record:
            from app.core.config import reveal

            errors = json.loads(reveal(record.payload)).get("errors", [])
            failure = ""
            if state == "Failed":
                failure = "Delivery failure " + (", ".join(
                    delivery_error(e.get("code")) for e in errors if isinstance(e, dict)
                ) or "without a code")
            notice_status(db, notice, state, failure)


def instagram_entry(db, entry, delivery_id, sample):
    """Classify dashboard samples before any customer, AI or account writes."""
    owner = str(entry.get("id") or "")
    sample = sample or owner == "0" or entry.get("is_test") is True
    account = None
    if owner and not sample:
        account = (
            db.query(Account)
            .filter_by(
                external=owner, platform="Instagram", demo=False, status="Connected"
            )
            .first()
        )
    counts = Counter()

    def route(kind, sender, text, event, stamp, post="", test=False):
        label = "Comment" if kind == "Comment" else "Message"
        isolated = sample or test
        if not (
            isinstance(sender, dict)
            and sender.get("id")
            and event
            and isinstance(text, str)
            and text.strip()
        ):
            result = "Incomplete or unsupported"
        elif isolated:
            result = "Verified sample"
        elif not account:
            result = "Unmatched account"
        else:
            outcome = accept(db, account, sender, text, event, kind, post, stamp)
            result = (
                "Ignored"
                if not outcome
                else "Duplicate"
                if outcome.get("duplicate")
                else "Processed"
            )
        counts[isolated, label, result] += 1

    def message(item, test=False):
        msg = item.get("message") or {}
        isolated = sample or test or item.get("is_test") is True
        if not isinstance(msg, dict) or not msg or msg.get("is_echo"):
            counts[isolated, "Messaging", "Ignored echo or non-message"] += 1
            return
        recipient = (item.get("recipient") or {}).get("id")
        if account and recipient and str(recipient) != account.external:
            counts[isolated, "Messaging", "Recipient mismatch"] += 1
            return
        route(
            "DM",
            item.get("sender"),
            msg.get("text"),
            msg.get("mid"),
            item.get("timestamp", entry.get("time")),
            test=isolated,
        )

    def media_id(value, test):
        media = (value.get("media") or {}).get("id") or value.get("media_id")
        if media or not account or test:
            return str(media or "")
        parent = value.get("parent_id") or (value.get("parent") or {}).get("id")
        if parent:
            saved = (
                db.query(Comment.post)
                .join(Message, Message.id == Comment.message)
                .join(Event, Event.id == Message.event)
                .filter(Event.account == account.id, Message.external == str(parent))
                .scalar()
            )
            if saved:
                return saved
        if str(value.get("id", "")).isdigit() and not DEMO:
            from app.integrations.social import ProviderError, graph

            try:
                data = graph(account, str(value["id"]), params={"fields": "media"})
                return (data.get("media") or {}).get("id", "")
            except ProviderError:
                pass
        return ""

    for change in entry.get("changes") or []:
        value = change.get("value") or {}
        if not isinstance(value, dict):
            counts[sample, "Change", "Invalid value"] += 1
            continue
        test = change.get("is_test") is True or value.get("is_test") is True
        if change.get("field") == "comments":
            route(
                "Comment",
                value.get("from"),
                value.get("text"),
                value.get("id"),
                entry.get("time"),
                media_id(value, test),
                test,
            )
        elif change.get("field") == "messages":
            message(value, test)
    for item in entry.get("messaging") or []:
        message(item)
    for (isolated, label, result), count in counts.items():
        prefix = "Instagram test" if isolated else "Instagram webhook"
        detail = f"Receipt #{delivery_id} · {result} · Count {count}"
        if isolated:
            detail += " · No customer actions"
        db.add(Audit(platform="Instagram", action=f"{prefix} · {label}", detail=detail))
    if account and any(key[2] == "Processed" for key in counts):
        account.synced = now()


def ingest(db, payload, delivery_id=None):
    for entry in payload.get("entry", []):
        if payload.get("object") == "instagram":
            instagram_entry(db, entry, delivery_id, payload.get("is_test") is True)
            continue
        a = (
            db.query(Account)
            .filter_by(external=str(entry["id"]), demo=False, status="Connected")
            .first()
        )
        for ch in entry.get("changes", []):
            v = ch.get("value", {})
            if ch.get("field") == "messages":
                if payload.get("object") == "whatsapp_business_account" and not payload.get("is_test"):
                    from app.services.whatsapp import receive

                    receive(db, entry, v)
                for status in v.get("statuses", []):
                    receipt(db, entry, v, status)
                continue
            if not a:
                continue
            if (
                ch["field"] == "feed"
                and v.get("item") == "comment"
                and v.get("verb") == "add"
            ):
                if a.platform == "Facebook" and any(
                    x.get("is_test") for x in (payload, entry, ch, v)
                ):
                    db.add(
                        Audit(
                            action="Facebook feed · verified sample",
                            platform="Facebook",
                            detail="No customer actions",
                        )
                    )
                    continue
                if (
                    a.platform == "Facebook"
                    and v.get("comment_id")
                    and v.get("post_id")
                ):
                    from app.integrations import social
                    from app.integrations.sync import FB_FIELDS, facebook_item
                    from app.services.facebook_live import active, receive

                    if active(db, a, "Comment"):
                        cid = str(v["comment_id"])
                        if not cid.replace("_", "").isdigit():
                            continue
                        node = social.graph(a, cid, params={"fields": FB_FIELDS})
                        if node.get("id") == cid and node.get("created_time"):
                            # Prefer the Graph author. Fill missing fields from the signed feed event only.
                            author = node.get("from") or {}
                            signed = v.get("from") or {
                                "id": v.get("sender_id"),
                                "name": v.get("sender_name"),
                            }
                            if (
                                signed.get("id")
                                and author.get("id") in (None, signed["id"])
                                or not author
                                and signed.get("name")
                            ):
                                node["from"] = {
                                    **signed,
                                    **{
                                        k: value for k, value in author.items() if value
                                    },
                                }
                            item = facebook_item(node, v["post_id"])
                            if not receive(db, a, item, "Comment") and (
                                item.get("customer") or item.get("name")
                            ):
                                from app.integrations.facebook_public import enrich
                                from app.models import Event, Message

                                src = (
                                    db.query(Message)
                                    .join(Event, Event.id == Message.event)
                                    .filter(
                                        Event.account == a.id,
                                        Event.external == cid,
                                        Message.sender == "Customer",
                                    )
                                    .first()
                                )
                                enrich(db, a, src, item)
                        continue
                if a.platform == "Facebook" and not (v.get("from") or {}).get("id"):
                    from app.integrations.sync import archive, facebook_item

                    cid = v.get("comment_id")
                    if cid and v.get("post_id") and v.get("message"):
                        from app.integrations import social
                        from app.services import automation

                        channel = automation.channel(db, a, "Comment")
                        trial = (
                            channel
                            and channel.test_text
                            and automation.test_code_matches(channel, v["message"])
                            and channel.deadline > now()
                        )
                        if trial:
                            live = social.graph(
                                a,
                                str(cid),
                                params={
                                    "fields": "id,message,from,created_time,can_comment,can_hide,is_hidden"
                                },
                            )
                            if (
                                live.get("id") == cid
                                and live.get("message") == v["message"]
                                and live.get("can_comment") is True
                            ):
                                accept(
                                    db,
                                    a,
                                    live.get("from") or {"id": "unavailable-" + cid},
                                    v["message"],
                                    cid,
                                    "Comment",
                                    v["post_id"],
                                    v.get("created_time", entry.get("time", 0)),
                                )
                                continue
                        archive(db, a, facebook_item({**v, "id": cid}, v["post_id"]))
                        db.add(
                            Audit(
                                action="Facebook feed · author withheld",
                                platform="Facebook",
                                detail="Queued for enrichment on sync",
                            )
                        )
                    continue
                outcome = accept(
                    db,
                    a,
                    v.get("from", {}),
                    v.get("message"),
                    v.get("comment_id"),
                    "Comment",
                    v.get("post_id", ""),
                    v.get("created_time", entry.get("time", 0)),
                )
                if a.platform == "Facebook":
                    db.add(
                        Audit(
                            action="Facebook feed · comment",
                            platform="Facebook",
                            detail="Processed"
                            if outcome and not outcome.get("duplicate")
                            else "Ignored or duplicate",
                        )
                    )
            if ch["field"] == "comments":
                accept(
                    db,
                    a,
                    v.get("from", {}),
                    v.get("text"),
                    v.get("id"),
                    "Comment",
                    v.get("media", {}).get("id", ""),
                    entry.get("time", 0),
                )
        if a:
            for item in entry.get("messaging", []):
                m = item.get("message", {})
                if a.platform == "Facebook":
                    from app.integrations.sync import timestamp
                    from app.services.facebook_live import active, receive

                    if any(
                        v.get("is_test") for v in (payload, entry, item, m)
                    ) or m.get("is_echo"):
                        continue
                    recipient = (item.get("recipient") or {}).get("id")
                    if recipient and recipient != a.external:
                        continue
                    if active(db, a, "DM"):
                        sender = item.get("sender") or {}
                        if m.get("mid") and m.get("text") and item.get("timestamp"):
                            received = receive(
                                db,
                                a,
                                dict(
                                    event=m["mid"],
                                    customer=sender.get("id"),
                                    name=sender.get("name"),
                                    recipient=recipient,
                                    text=m["text"],
                                    time=timestamp(item["timestamp"]),
                                ),
                                "DM",
                            )
                            db.add(
                                Audit(
                                    platform="Facebook",
                                    action="Facebook webhook · Message",
                                    detail=f"Receipt #{delivery_id} · "
                                    + (
                                        "Processed"
                                        if received
                                        else "Duplicate or ineligible"
                                    ),
                                )
                            )
                        continue
                if not m.get("is_echo"):
                    accept(
                        db,
                        a,
                        item["sender"],
                        m.get("text"),
                        m.get("mid"),
                        "DM",
                        stamp=item.get("timestamp", 0),
                    )
            a.synced = now()


@api.post("/webhooks/meta")
@api.post("/webhooks/whatsapp")
async def webhook(request: Request):
    key = env("META_APP_SECRET")
    require(not DEMO and key)
    raw = await request.body()
    request.state.signature_status = "rejected"
    require(
        hmac.compare_digest(
            (
                "sha256=" + hmac.new(key.encode(), raw, hashlib.sha256).hexdigest()
            ).encode(),
            request.headers.get("x-hub-signature-256", "").encode(),
        )
    )
    request.state.signature_status = "verified"
    with Session.begin() as db:
        require(len(raw) <= 2_000_000, "Webhook too large", 413)
        try:
            body = json.loads(raw)
            require(
                isinstance(body, dict) and isinstance(body.get("entry"), list),
                "Invalid event envelope",
                400,
            )
        except ValueError:
            require(False, "Invalid JSON", 400)
        key = hashlib.sha256(raw).hexdigest()
        try:
            with db.begin_nested():
                record = add(
                    db,
                    Delivery(signature=key, source="Meta", payload=seal(raw.decode())),
                )
                queue(db, "ingest", record.id)
                request.state.receipt = record.id
        except IntegrityError:
            existing = db.query(Delivery).filter_by(signature=key).first()
            if not existing:
                raise
            request.state.receipt = existing.id
            request.state.duplicate = True
    return {"ok": True}
