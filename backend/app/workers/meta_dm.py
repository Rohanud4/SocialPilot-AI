"""Read-only fallback for missed push deliveries. Outbound actions stay in LangGraph."""

from dataclasses import dataclass, field
import json
import logging
import time
from urllib.parse import quote
from sqlalchemy.exc import SQLAlchemyError
from app.core.config import BASE, DEMO, env, approved
from app.models import Session, Account, Event, Settings, Audit, now
from app.integrations import social as api
from app.integrations.sync import timestamp
from app.services import automation, facebook_live
from app.schemas import Incoming
from app.agents.workflow import process

log = logging.getLogger("uvicorn.error")
states = {}
FIELDS = "id,from,to,message,created_time"


@dataclass
class State:
    due: float = 0
    extra: float = 0
    failures: int = 0
    idle: int = 0
    requests: int = 0
    usage: int = 0
    last: str = ""
    newest: str = ""
    error: str = ""
    partial: bool = False
    pages: dict = field(default_factory=dict)
    messages: dict = field(default_factory=dict)

    def complete(self, received):
        self.failures = 0
        self.error = ""
        self.last = now()
        self.idle = 0 if received else self.idle + 1
        interval = 30 if self.idle < 3 else 60 if self.idle < 10 else 120
        # Pace the next traversal using the actual number of Graph reads.
        self.due = time.monotonic() + max(
            interval,
            30 * self.requests,
            600 if self.usage >= 85 else 180 if self.usage >= 65 else 0,
        )

    def fail(self, exc):
        self.failures += 1
        self.error = type(exc).__name__
        delay = max(
            getattr(exc, "retry_after", 0),
            min(900, 15 * 2 ** min(self.failures - 1, 6)),
        )
        if "rate limit" in str(exc).lower():
            delay = max(120, delay)
        self.due = time.monotonic() + delay
        return delay


def health():
    return [
        dict(
            platform=k[0],
            last_success=s.last or None,
            newest_incoming=s.newest or None,
            failures=s.failures,
            error=s.error,
            partial=s.partial,
            next_seconds=max(0, round(s.due - time.monotonic())),
        )
        for k, s in states.copy().items()
    ]


def usage(value):
    if isinstance(value, list):
        return max((usage(i) for i in value), default=0)
    if isinstance(value, dict):
        return max(
            (
                v
                if k in ("call_count", "total_time", "total_cputime")
                and isinstance(v, (float, int))
                else usage(v)
                for k, v in value.items()
            ),
            default=0,
        )
    return 0


def read(a, path, params, s):
    s.requests += 1
    response = api.request("GET", api.GRAPH + path, api.token(a), params=params)
    for h in ("x-app-usage", "x-page-usage", "x-business-use-case-usage"):
        try:
            s.usage = max(s.usage, usage(json.loads(response.headers.get(h, "{}"))))
        except (ValueError, TypeError):
            pass
    return response.json()


def cursor(page):
    p = page.get("paging") or {}
    return (p.get("cursors") or {}).get("after") if p.get("next") else None


def scan(a, s, cutoff):
    ig = a.platform == "Instagram"
    path = ((a.page_id or a.external) if ig else a.external) + "/conversations"
    params = dict(
        platform="instagram" if ig else "messenger",
        fields="id,updated_time,messages.limit(20){" + FIELDS + "}",
        limit=25,
    )
    s.requests = s.usage = 0
    s.partial = False
    found = {}

    def more():
        if s.requests >= 8 or s.usage >= 85:
            s.partial = True
            return False
        return True

    def conversation(t, folder):
        batch = t.get("messages") or {}
        seen = set()
        checkpoint = (folder, t["id"])
        while True:
            stamps = []
            for item in batch.get("data", []):
                sender = item.get("from") or {}
                who = sender.get("id")
                try:
                    stamp = (
                        timestamp(item["created_time"])
                        if item.get("created_time")
                        else ""
                    )
                except (ValueError, TypeError, OverflowError):
                    continue
                if not stamp:
                    continue
                stamps.append(stamp)
                key = item.get("id")
                text = item.get("message")
                if (
                    not key
                    or not who
                    or who in (a.external, a.page_id)
                    or item.get("is_echo")
                ):
                    continue
                if [r.get("id") for r in (item.get("to") or {}).get("data", [])] != [
                    a.external
                ]:
                    continue
                s.newest = max(s.newest, stamp)
                if (
                    stamp < cutoff
                    or stamp > api.later(60)
                    or not isinstance(text, str)
                    or not text.strip()
                ):
                    continue
                found[key] = dict(
                    event=key,
                    customer=who,
                    name=sender.get("username") or sender.get("name") or "",
                    recipient=a.external,
                    text=text,
                    time=stamp,
                )
            after = cursor(batch)
            # Resume older pages on subsequent passes when the read budget ends.
            # The embedded first page is always inspected for fresh messages.
            if checkpoint in s.messages:
                after = s.messages.pop(checkpoint)
            if not after or after in seen or (stamps and min(stamps) < cutoff):
                break
            if not more():
                s.messages[checkpoint] = after
                if len(s.messages) > 2048:
                    s.messages.pop(next(iter(s.messages)))
                break
            seen.add(after)
            batch = read(
                a,
                quote(t["id"], safe="") + "/messages",
                dict(fields=FIELDS, limit=50, after=after),
                s,
            )

    def walk(query, folder):
        seen = set()
        if folder in s.pages:
            query = {**query, "after": s.pages[folder]}
        while True:
            page = read(a, path, query, s)
            for thread in page["data"]:
                conversation(thread, folder)
            after = cursor(page)
            if not after or after in seen:
                s.pages.pop(folder, None)
                break
            s.pages[folder] = after
            if not more():
                break
            seen.add(after)
            query = {**query, "after": after}

    walk(params, "default")
    # Some Graph versions return identical sets for both folders. De-duplicate
    # by message ID. Never treat a spam folder as an eligible customer inbox.
    if ("extra" in s.pages or time.monotonic() >= s.extra) and more():
        s.extra = time.monotonic() + 600
        try:
            walk(dict(params, folder="requests" if ig else "other"), "extra")
        except api.ProviderError:
            s.partial = True
            log.warning("Meta DM optional folder unavailable platform=%s", a.platform)
    return sorted(found.values(), key=lambda v: v["time"])


def enabled(db, a):
    cfg = db.get(Settings, 1)
    row = automation.channel(db, a, "DM")
    if not (
        approved("reply")
        and cfg
        and cfg.enabled
        and cfg.automation
        and row
        and not a.demo
        and a.status == "Connected"
    ):
        return None
    if (row.enabled and row.verified) or (
        row.test_text == automation.FIRST_ELIGIBLE and not row.test_event
    ):
        return row.since


def deliver(db, a, item, since):
    if (
        enabled(db, a) != since
        or db.query(Account).filter_by(demo=False, external=item["customer"]).first()
    ):
        return False
    if db.query(Event.id).filter_by(account=a.id, external=item["event"]).first():
        return False
    if a.platform == "Facebook":
        return facebook_live.receive(db, a, item, "DM")
    incoming = Incoming(
        platform=a.platform,
        kind="DM",
        **{k: v for k, v in item.items() if k != "recipient"},
    )
    if process(db, a, incoming).get("duplicate"):
        return False
    db.add(
        Audit(platform=a.platform, action="Instagram Graph sync", detail="DM received")
    )
    return True


def poll():
    if DEMO:
        return
    with Session() as db:
        targets = [
            (a, since)
            for a in db.query(Account).filter(
                Account.platform.in_(["Facebook", "Instagram"]),
                Account.demo.is_(False),
                Account.status == "Connected",
            )
            if (since := enabled(db, a))
        ]
    for a, since in targets:
        s = states.setdefault((a.platform, a.id), State())
        if time.monotonic() < s.due:
            continue
        try:
            items = scan(a, s, max(since, api.later(-3600)))
            received = 0
            for item in items:
                with Session.begin() as db:
                    current = db.get(Account, a.id)
                    if not current or current.external != a.external:
                        break
                    received += int(deliver(db, current, item, since))
            s.complete(received)
            log.info(
                "Meta DM fallback platform=%s reads=%s eligible=%s new=%s partial=%s",
                a.platform,
                s.requests,
                len(items),
                received,
                s.partial,
            )
        except (
            api.ProviderError,
            api.Wait,
            api.Unknown,
            KeyError,
            ValueError,
            SQLAlchemyError,
            TypeError,
        ) as exc:
            delay = s.fail(exc)
            log.warning(
                "Meta DM fallback platform=%s failure=%s retry_seconds=%s",
                a.platform,
                s.error,
                delay,
            )
            with Session.begin() as db:
                db.add(
                    Audit(
                        platform=a.platform,
                        action="DM fallback deferred",
                        detail=f"{s.error} · next attempt in {delay} seconds",
                    )
                )


subscription_status = {}


def check_subscriptions():
    """Detect configuration drift without ever subscribing or changing a callback."""
    app = env("META_APP_ID")
    secret = env("META_APP_SECRET")
    if DEMO or not app or not app.isdigit() or not secret:
        return
    expected = (env("META_WEBHOOK_BASE") or BASE).rstrip("/") + "/webhooks/meta"
    try:
        response = api.request(
            "GET", api.GRAPH + app + "/subscriptions", app + "|" + secret
        )
        rows = {entry["object"]: entry for entry in response.json()["data"]}
        for name in ("instagram", "page"):
            row = rows.get(name, {})
            valid = bool(
                row.get("active")
                and row.get("callback_url") == expected
                and any(f.get("name") == "messages" for f in row.get("fields", []))
            )
            if subscription_status.get(name) != valid:
                log.info(
                    "Meta DM subscription object=%s active_messages_and_callback_match=%s",
                    name,
                    valid,
                )
            subscription_status[name] = valid
        subscription_status["checked"] = now()
    except (api.ProviderError, api.Wait, api.Unknown, ValueError, KeyError, TypeError):
        subscription_status.update(instagram=None, page=None, checked=now())
        log.warning(
            "Meta subscription status unavailable. DM recovery remains independent."
        )
