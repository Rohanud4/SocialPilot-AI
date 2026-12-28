"""Inbound Meta customer service. Separate from department notifications."""

import hashlib
import json
import re
from datetime import UTC, datetime
from functools import lru_cache
from time import time

import httpx
from langgraph.graph import StateGraph
from sqlalchemy import update

from app.agents import provider
from app.core.config import DEMO, approved, env, reveal, seal
from app.integrations.social import GRAPH
from app.models import (
    Account,
    Customer,
    Delivery,
    Dept,
    Event,
    Job,
    Message,
    ResponseExample,
    Settings,
    Thread,
    now,
    queue,
)
from app.services import collection, interaction_cutoff
from app.services.security import add, mask


def receive(db, entry, value):
    metadata = value.get("metadata") or {}
    number = env("WHATSAPP_PHONE_NUMBER_ID")
    waba = env("WHATSAPP_BUSINESS_ACCOUNT_ID")
    if (
        DEMO
        or not number
        or not waba
        or str(entry.get("id")) != waba
        or str(metadata.get("phone_number_id")) != number
    ):
        return
    own = re.sub(r"\D", "", metadata.get("display_phone_number") or "")
    for item in value.get("messages") or []:
        if not isinstance(item, dict) or item.get("type") != "text":
            continue
        sender, mid = item.get("from"), item.get("id")
        body = (item.get("text") or {}).get("body")
        if (
            not isinstance(sender, str)
            or not re.fullmatch(r"[1-9][0-9]{6,14}", sender)
            or sender == own
            or not isinstance(mid, str)
            or not mid.startswith("wamid.")
            or not isinstance(body, str)
            or not body.strip()
        ):
            continue
        try:
            stamp = datetime.fromtimestamp(int(item["timestamp"]), UTC).isoformat()
        except (ValueError, TypeError, KeyError, OSError, OverflowError):
            continue
        if not interaction_cutoff.accepts(db, stamp):
            continue
        account = (
            db.query(Account)
            .filter_by(platform="WhatsApp", external=number, demo=False)
            .first()
        )
        if not account:
            account = add(
                db,
                Account(
                    platform="WhatsApp",
                    external=number,
                    demo=False,
                    page_id=waba,
                    name="WhatsApp Business",
                ),
            )
        if account.status != "Connected" or (
            account.page_id and account.page_id != waba
        ):
            continue
        if not account.page_id:
            account.page_id = waba
        if db.query(Event).filter_by(account=account.id, external=mid).first():
            continue
        event = add(
            db, Event(account=account.id, external=mid, payload=seal(json.dumps(item)))
        )
        key = "wa-" + hashlib.sha256((number + ":" + sender).encode()).hexdigest()
        customer = (
            db.query(Customer).filter_by(account=account.id, external=key).first()
        )
        if not customer:
            customer = add(
                db, Customer(account=account.id, external=key, name="WhatsApp customer")
            )
        thread = db.query(Thread).filter_by(customer=customer.id).first()
        if not thread:
            thread = add(db, Thread(customer=customer.id))
        account.synced = now()
        thread.last = mask(body)[:180]
        thread.unread += 1
        msg = add(
            db,
            Message(
                thread=thread.id,
                event=event.id,
                sender="Customer",
                kind="DM",
                external=mid,
                body=seal(body),
                source_time=stamp,
            ),
        )
        if re.search(
            r"^\s*stop[.! ]*$|\b(stop messaging|unsubscribe|do not message|don't message)\b",
            body,
            re.IGNORECASE,
        ):
            customer.consent = "no"
        reason = blocked(db, msg)
        if reason:
            msg.error = reason
        else:
            queue(db, "wa_reply", msg.id)


def blocked(db, msg):
    cfg = db.get(Settings, 1)
    thread = db.get(Thread, msg.thread)
    customer = db.get(Customer, thread.customer)
    account = db.get(Account, customer.account)
    if (
        not approved("reply")
        or not cfg.enabled
        or not cfg.automation
        or env("ALLOW_WHATSAPP_REPLIES") != "true"
    ):
        return "WhatsApp replies disabled"
    if (
        account.platform != "WhatsApp"
        or account.demo
        or account.status != "Connected"
        or account.external != env("WHATSAPP_PHONE_NUMBER_ID")
        or account.page_id != env("WHATSAPP_BUSINESS_ACCOUNT_ID")
        or not env("WHATSAPP_ACCESS_TOKEN")
    ):
        return "WhatsApp configuration unavailable"
    if (
        thread.owner != "AI"
        or thread.manual
        or thread.status != "Open"
        or customer.consent == "no"
    ):
        return "Conversation paused or opted out"
    if collection.declined(reveal(msg.body)):
        return "Customer declined"
    stamp = datetime.fromisoformat(msg.source_time)
    since = env("WHATSAPP_REPLIES_FROM")
    if (
        not since
        or stamp < datetime.fromisoformat(since)
        or not 0 <= (datetime.now(UTC) - stamp).total_seconds() < 86400
    ):
        return "Outside active customer service window"
    return ""


def dataset_answer(db, text):
    normalized = text.casefold().strip().rstrip("!?.")
    for row in db.query(ResponseExample).filter(
        ResponseExample.action.in_(("reply", "public_reply")),
        ResponseExample.requires_live_data.is_(False),
        ResponseExample.moderation_review.is_(False),
        ResponseExample.auto_delete.is_(False),
        ResponseExample.channel == "any",
    ):
        if (
            row.message.casefold().strip().rstrip("!?.") == normalized
            and row.reply
            and mask(row.reply) == row.reply
            and "http" not in row.reply.lower()
            and "{" not in row.reply
            and "[" not in row.reply
        ):
            return {"engine": "Dataset", "reply": row.reply, "intent": row.intent}
    return None


def generate(state):
    if state.get("dataset"):
        return state["dataset"]
    text = state["text"]
    try:
        decision = provider.analyze(mask(text), state["history"], timeout=5)
    except (
        httpx.HTTPError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
    ) as exc:
        state["error"] = type(exc).__name__
        if isinstance(exc, httpx.HTTPStatusError):
            state["error"] += f" HTTP {exc.response.status_code}"
        decision = None
    if decision:
        reply = decision.customer_reply.strip()
        if (
            reply
            and mask(reply) == reply
            and len(reply) <= 4096
            and not re.search(r"https?://|www\.", reply, re.IGNORECASE)
        ):
            return {
                "reply": reply,
                "engine": env("AI_PROVIDER", "gemini"),
                "intent": decision.intent,
            }
    if re.fullmatch(r"(hello|hi|hey)[!?. ]*", text.strip(), re.IGNORECASE):
        return {
            "reply": "Hello! How can we help you today?",
            "engine": "Greeting fallback",
            "error": state.get("error", "No usable AI reply"),
        }
    return {"error": state.get("error", "No usable AI reply")}


graph = StateGraph(dict)
graph.add_node("generate", generate)
graph.set_entry_point("generate")
graph.set_finish_point("generate")
workflow = graph.compile()


def dispatch(db, job):
    msg = db.get(Message, job.target)
    reason = blocked(db, msg)
    if reason or db.query(Message).filter_by(reply_key=job.key).first():
        job.state, job.error = "Review", reason or "Already attempted"
        return
    history = [
        row.intent
        for row in db.query(Message)
        .filter_by(thread=msg.thread, sender="Customer")
        .filter(Message.id < msg.id)
        .order_by(Message.id.desc())
        .limit(5)
        if row.intent
    ]
    sender = json.loads(reveal(db.get(Event, msg.event).payload))["from"]
    jid = job.id
    text = reveal(msg.body)
    dataset = dataset_answer(db, text)
    db.commit()
    result = workflow.invoke(
        {"text": text, "history": history[::-1], "dataset": dataset}
    )
    db.execute(update(Job).where(Job.id == jid).values(updated=now()))
    db.expire_all()
    reason = blocked(db, msg)
    msg.intent = result.get("intent", "")
    msg.decision = {k: v for k, v in result.items() if k in ("engine", "error")}
    if reason or not result.get("reply"):
        job.state = "Review"
        msg.error = job.error = reason or result["error"]
        return
    reply = result["reply"]
    out = add(
        db,
        Message(
            thread=msg.thread,
            event=msg.event,
            sender="AI",
            kind="DM",
            body=seal(reply),
            reply_key=job.key,
            status="Sending",
        ),
    )
    oid = out.id
    payload = {
        "messaging_product": "whatsapp",
        "to": sender,
        "type": "text",
        "context": {"message_id": msg.external},
        "text": {"body": reply},
    }
    db.commit()  # Durable single submission boundary, never retry ambiguous writes.
    status, error, mid, http = "Review", "Unconfirmed submission", "", None
    try:
        response = httpx.post(
            GRAPH + env("WHATSAPP_PHONE_NUMBER_ID") + "/messages",
            headers={"Authorization": "Bearer " + env("WHATSAPP_ACCESS_TOKEN")},
            json=payload,
            timeout=15,
            trust_env=False,
        )
        http = response.status_code
        data = response.json()
        if response.is_success:
            candidate = data["messages"][0]["id"]
            if isinstance(candidate, str) and candidate.startswith("wamid."):
                status, error, mid = "Accepted", "", candidate
        else:
            code = data.get("error", {}).get("code")
            status = "Failed" if 400 <= http < 500 else "Review"
            error = (
                f"Meta HTTP {http} code {code if isinstance(code, int) else 'unknown'}"
            )
    except (
        httpx.HTTPError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
    ) as exc:
        error = "Unconfirmed submission: " + type(exc).__name__
    db.execute(
        update(Message)
        .where(Message.id == oid)
        .values(
            external=mid,
            status=status,
            error=error,
            decision={"http": http},
            source_time=now(),
        )
    )
    job.state, job.error = ("Done" if mid else status), error
    if mid:
        # A receipt may have arrived before the HTTP response was committed.
        for state in STATES:
            signature = hashlib.sha256(f"wa:{mid}:{state}".encode()).hexdigest()
            early = db.query(Delivery).filter_by(signature=signature).first()
            if early:
                apply_status(
                    db, mid, state, json.loads(reveal(early.payload)).get("errors", [])
                )


STATES = ("Sent", "Failed", "Delivered", "Read")


def apply_status(db, mid, state, errors):
    row = (
        db.query(Message)
        .filter(Message.external == mid, Message.reply_key.startswith("wa_reply:"))
        .with_for_update()
        .first()
    )
    if not row or (
        row.status in STATES and STATES.index(row.status) >= STATES.index(state)
    ):
        return
    row.status = state
    codes = [
        str(e["code"])
        for e in errors
        if isinstance(e, dict) and isinstance(e.get("code"), int)
    ]
    row.error = ("Meta delivery failed " + ",".join(codes)) if state == "Failed" else ""


@lru_cache(maxsize=2)
def sender_health(minute):
    number = env("WHATSAPP_PHONE_NUMBER_ID")
    if not number or not env("WHATSAPP_ACCESS_TOKEN"):
        return "Missing settings", "Unavailable", now()
    try:
        response = httpx.get(
            GRAPH + number,
            params={"fields": "id,health_status"},
            headers={"Authorization": "Bearer " + env("WHATSAPP_ACCESS_TOKEN")},
            timeout=5,
            trust_env=False,
        )
        data = response.json()
        if not response.is_success or data.get("id") != number:
            return f"HTTP {response.status_code}", "Check sender and token", now()
        states = []
        for item in data.get("health_status", {}).get("entities", []):
            if item.get("can_send_message") != "AVAILABLE":
                codes = ", ".join(
                    str(e.get("error_code")) for e in item.get("errors", [])
                )
                states.append(
                    f"{item.get('entity_type')} {item.get('can_send_message')} {codes}"
                )
        return (
            "Connected",
            " · ".join(states)
            or data.get("health_status", {}).get("can_send_message", "Unknown"),
            now(),
        )
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return "Check failed", "Unavailable", now()


def health(db):
    from app.services.notification import recipient_state

    auth, info, checked = (
        sender_health(int(time() // 60)) if not DEMO else ("Demo", "Simulation", now())
    )
    cfg = db.get(Settings, 1)
    replies = (
        approved("reply")
        and cfg.enabled
        and cfg.automation
        and env("ALLOW_WHATSAPP_REPLIES") == "true"
        and env("WHATSAPP_REPLIES_FROM")
    )
    inbound = (
        db.query(Account)
        .filter_by(
            platform="WhatsApp", external=env("WHATSAPP_PHONE_NUMBER_ID"), demo=False
        )
        .first()
    )
    status = (
        db.query(Delivery)
        .filter(Delivery.source.in_(["WhatsApp " + s for s in STATES]))
        .order_by(Delivery.id.desc())
        .first()
    )
    return {
        "auth": auth,
        "health": info,
        "checked": checked,
        "signed": bool(env("META_APP_SECRET")),
        "inbound": inbound.synced if inbound else None,
        "status": status.created if status else None,
        "replies": "On" if replies else "Off",
        "forwarding": "On · new eligible leads"
        if approved("notify") and env("WHATSAPP_FORWARD_FROM")
        else "Off",
        "recipients": {
            name: recipient_state(db, db.query(Dept).filter_by(name=name).first())
            for name in ("Sales", "Complaints")
        },
    }
