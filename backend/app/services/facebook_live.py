"""Facebook-only live reads. Historical rows never enter the delivery queue."""

from app.core.config import DEMO, approved
from app.models import (
    Account,
    Audit,
    Event,
    Session,
    Settings,
    now,
)
from app.integrations import social as api
from app.integrations.sync import (
    pages,
    timestamp,
    facebook_item,
    facebook_metadata,
    FB_FIELDS,
)
from app.schemas import Incoming
from app.services import automation
from sqlalchemy.exc import SQLAlchemyError


def active(db, a, kind):
    if (
        DEMO
        or a.demo
        or a.platform != "Facebook"
        or a.status != "Connected"
        or not approved("reply")
    ):
        return None
    cfg = db.get(Settings, 1)
    row = automation.channel(db, a, kind)
    if (
        cfg.automation
        and cfg.enabled
        and row
        and (
            row.enabled
            and row.verified
            or row.test_text == automation.FIRST_ELIGIBLE
            and not row.test_event
        )
    ):
        return max(row.since, api.later(-3600))


def profile(a, uid):
    if not uid.isdigit():
        return {}, ""
    try:
        data = api.graph(a, uid, params={"fields": "id,name,profile_pic"})
        if data.get("id") == uid:
            pic = data.get("profile_pic", "")
            return data, pic if pic.startswith(
                "https://"
            ) and "access_token" not in pic.lower() else ""
    except (api.ProviderError, api.Wait, api.Unknown):
        pass
    return {}, ""


def receive(db, a, item, kind):
    from app.agents.workflow import process

    cutoff = active(db, a, kind)
    if (
        not cutoff
        or not item.get("time")
        or not cutoff <= item["time"] <= api.later(60)
    ):
        return False
    key = item["event"]
    if not key or not item.get("text") or item.get("hidden"):
        return False
    if db.query(Event).filter_by(account=a.id, external=key).first():
        return False
    uid = item.get("customer")
    if uid and (
        uid == a.page_id
        or db.query(Account).filter_by(external=uid, demo=False).first()
    ):
        return False
    meta = facebook_metadata(item)
    name = item.get("name")
    if kind == "DM":
        if not uid or item.get("recipient") != a.external:
            return False
        data, pic = profile(a, uid)
        name = name or data.get("name")
        if pic:
            meta["picture"] = pic
    elif not uid:
        if item.get("parent") or not item.get("post"):
            return False
        uid = "unavailable-" + key
        caps = item.get("capabilities", {})
        meta["public_target"] = bool(
            caps.get("can_comment") is True
            and caps.get("can_hide") is True
            and item.get("hidden") is False
            and key.startswith(item["post"].split("_")[-1] + "_")
        )
    event = Incoming(
        platform="Facebook",
        kind=kind,
        event=key,
        customer=uid,
        name=name or "Unavailable",
        text=item["text"],
        post=item.get("post", ""),
        time=item["time"],
    )
    result = process(db, a, event, facebook_meta=meta)
    if not result.get("duplicate"):
        db.add(
            Audit(
                platform="Facebook", action="Facebook live " + kind, detail="Processed"
            )
        )
    return True


def read_edge(a, kind):
    if kind == "DM":
        for thread in pages(
            a,
            a.external + "/conversations",
            dict(
                platform="messenger",
                fields="id,messages.limit(20){id,from,to,message,created_time}",
                limit=20,
            ),
            limit=2,
        ):
            for v in thread.get("messages", {}).get("data", []):
                sender = v.get("from") or {}
                if v.get("created_time") and [
                    p.get("id") for p in v.get("to", {}).get("data", [])
                ] == [a.external]:
                    yield dict(
                        event=v["id"],
                        text=v.get("message"),
                        customer=sender.get("id"),
                        name=sender.get("name"),
                        recipient=a.external,
                        time=timestamp(v["created_time"]),
                    )
    else:
        for post in pages(
            a,
            a.external + "/posts",
            dict(
                fields="id,comments.order(reverse_chronological).limit(25){"
                + FB_FIELDS
                + "}",
                limit=15,
            ),
            limit=1,
        ):
            for v in post.get("comments", {}).get("data", []):
                if v.get("created_time"):
                    yield facebook_item(v, post["id"])


def poll():
    if DEMO:
        return
    with Session() as db:
        targets = [
            (a, k, s)
            for a in db.query(Account).filter_by(
                platform="Facebook", demo=False, status="Connected"
            )
            for k in ("Comment",)
            if (s := active(db, a, k))
        ]
    for a, kind, since in targets:
        try:
            events = sorted(
                (v for v in read_edge(a, kind) if v["time"] >= since),
                key=lambda v: v["time"],
            )
            for item in events:
                with Session.begin() as db:
                    current = db.get(Account, a.id)
                    if current.external == a.external:
                        receive(db, current, item, kind)
            with Session.begin() as db:
                db.query(Account).filter_by(id=a.id).update({"synced": now()})
        except (
            api.ProviderError,
            api.Unknown,
            api.Wait,
            ValueError,
            KeyError,
            SQLAlchemyError,
        ) as exc:
            with Session.begin() as db:
                db.add(
                    Audit(
                        platform="Facebook",
                        action="Facebook sync failed",
                        detail=kind
                        + " · "
                        + (
                            str(exc)
                            if isinstance(exc, api.ProviderError)
                            else type(exc).__name__
                        ),
                    )
                )
