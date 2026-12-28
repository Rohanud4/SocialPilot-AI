import re
import hmac
import secrets
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
from io import BytesIO
from time import monotonic
from typing import Literal
from uuid import uuid4

import av
from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from PIL import Image
from sqlalchemy.exc import IntegrityError

from app.agents.workflow import process
from app.core.config import DEMO, MEDIA, MEDIA_BASE, ORIGIN, approved, env, reveal, seal
from app.models import (
    Account,
    Audit,
    Comment,
    Consent,
    Customer,
    Dept,
    Job,
    Lead,
    Media,
    Message,
    Notice,
    Post,
    Product,
    Publication,
    Review,
    Session,
    Settings,
    Thread,
    User,
    now,
    queue,
)
from app.routes.read import analytics, fields, snapshot
from app.schemas import Config, Department, Incoming, Input, Publish
from app.services import engagement as eng, automation
from app.services.notification import notification
from app.services.security import add, digest, mask, masked, password, phone, require

api = APIRouter()


def database():
    with Session() as db:
        yield db
        db.commit()


DB = Depends(database)


def current(request: Request, db=DB):
    token = request.headers.get("Authorization", "").removeprefix(
        "Bearer "
    ) or request.cookies.get("pilot")
    u = db.query(User).filter_by(session=digest(token)).first() if token else None
    require(
        u and (u.role == 1 or u.department) and u.expires > now(),
        "Sign in required",
        401,
    )
    return u


auth = Depends(current)


def administrator(u=auth):
    require(u.role == 1)
    return u


admin = Depends(administrator)


@api.get("/accounts/whatsapp/health")
def whatsapp_health(u=admin, db=DB):
    from app.services.whatsapp import health

    return health(db)


def get(db, model, id):
    r = db.get(model, id)
    require(r, "Record not found", 404)
    return r


def access(row, u):
    require(u.role == 1 or u.department and row.department == u.department)
    return row


class Login(Input):
    name: str = "admin"
    password: str = ""


attempts = defaultdict(deque)


@api.post("/auth/login")
def login(d: Login, request: Request, response: Response, db=DB):
    bucket = attempts[request.client.host]
    while bucket and bucket[0] < monotonic() - 60:
        bucket.popleft()
    require(len(bucket) < 12, "Too many attempts", 429)
    bucket.append(monotonic())
    if DEMO and env("ADMIN_PASSWORD") and d.name == "admin" and not d.password:
        require(
            False, "This demo requires a password. Enter it and click Sign in.", 401
        )
    u = db.query(User).filter_by(name=d.name).first()
    require(
        u
        and (
            (DEMO and not env("ADMIN_PASSWORD") and u.role == 1 and not d.password)
            or hmac.compare_digest(
                password(d.password, u.password.split(":")[0]), u.password
            )
        ),
        "Invalid login",
        401,
    )
    token = secrets.token_urlsafe(40)
    u.session = digest(token)
    u.expires = (datetime.now(UTC) + timedelta(hours=12)).isoformat()
    response.set_cookie(
        "pilot",
        token,
        httponly=True,
        samesite="lax",
        secure=ORIGIN.startswith("https"),
        max_age=43200,
    )
    return {"name": u.name}


@api.post("/auth/logout")
def logout(response: Response, u=auth):
    u.session = ""
    response.delete_cookie("pilot")
    return {"ok": True}


@api.get("/auth/me")
def me(u=auth):
    return dict(name=u.name, admin=u.role == 1)


@api.get("/workspace")
def workspace(
    limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0), u=auth, db=DB
):
    return snapshot(db, u, limit, offset)


@api.get("/analytics")
def stats(days: int = Query(7, ge=1, le=90), u=admin, db=DB):
    return analytics(db, days)


@api.get("/records/{collection}")
def listing(
    collection: Literal[
        "accounts",
        "posts",
        "customers",
        "comments",
        "leads",
        "departments",
        "threads",
        "activity",
        "products",
        "notifications",
    ],
    q: str = "",
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    u=auth,
    db=DB,
):
    data = snapshot(db, u, limit, offset)
    items = (
        [t["customer"] for t in data["threads"]]
        if collection == "customers"
        else data[collection]
    )
    return [v for v in items if q.lower() in str(v).lower()]


@api.get("/customers/{id}")
def customer(id: int, u=auth, db=DB):
    t = db.query(Thread).filter_by(customer=id).first()
    require(t, "Unknown customer", 404)
    return history(t.id, u, db)


@api.get("/leads/{id}")
def detail(id: int, u=auth, db=DB):
    l = access(get(db, Lead, id), u)
    return fields(l, "code thread product department query status intent")


@api.get("/threads/{id}")
def history(id: int, u=auth, db=DB):
    t = access(get(db, Thread, id), u)
    c = get(db, Customer, t.customer)
    return dict(
        thread=id,
        captureStage="HUMAN_HANDOVER"
        if t.owner != "AI"
        else (t.capture or {}).get("stage"),
        name=f"Facebook customer #{c.id}"
        if c.name == "Unavailable" and db.get(Account, c.account).platform == "Facebook"
        else c.name,
        consent=c.consent,
        phone=masked(c.phone),
        messages=[
            dict(
                **fields(
                    m,
                    "sender kind language status intent external source_time error event",
                ),
                blocked=eng.unavailable(db, m, m.kind)
                if m.sender == "Customer"
                else "",
                moderation=fields(comment, "visibility status category")
                if (comment := db.query(Comment).filter_by(message=m.id).first())
                else None,
                youtubeMissing=(m.decision or {}).get("youtubeMissing", False),
                youtubeRoot=(m.decision or {}).get("youtubeRoot"),
                youtubeThread=(m.decision or {}).get("youtubeThread"),
                facebookReply=(m.decision or {}).get("facebookReply"),
                sentiment=(m.decision or {}).get("sentiment"),
                body=mask(reveal(m.body)),
            )
            for m in db.query(Message).filter_by(thread=id).order_by(Message.id)
        ],
        leads=[
            l.code
            for l in db.query(Lead).filter_by(thread=id)
            if u.role == 1 or l.department == u.department
        ],
    )


class Change(Input):
    message_id: int | None = None
    action: str
    text: str = ""
    department: int | None = None
    consent: bool = False


@api.post("/threads/{id}")
def thread_change(id: int, d: Change, u=auth, db=DB):
    t = access(get(db, Thread, id), u)
    c = db.get(Customer, t.customer)
    if d.action in ["Pause", "Take over", "Resume"]:
        t.owner = {"Pause": "Paused", "Take over": "Human", "Resume": "AI"}[d.action]
    elif d.action in ["Close", "Open"]:
        t.status = "Closed" if d.action == "Close" else "Open"
        t.owner = "Human"
    elif d.action == "Read":
        t.unread = 0
    elif d.action == "Assign":
        require(u.role == 1)
        t.department = get(db, Dept, d.department).id
        t.manual = True
    elif d.action == "Contact":
        require(u.role == 1)
        number = phone(d.text)
        require(not d.consent or number, "Invalid phone number", 422)
        if not d.consent or (c.phone and reveal(c.phone) != number):
            from app.services.notification import cancel_pending

            cancel_pending(db, c)
        c.phone = seal(number) if d.consent else ""
        c.consent = "yes" if d.consent else "no"
        db.add(Consent(customer=c.id, decision=c.consent, source=u.name))
    elif d.action == "Reply":
        require(DEMO or d.message_id, "Select a message to answer", 422)
        q = db.query(Message).filter_by(sender="Customer", thread=id)
        msg = (
            q.filter_by(id=d.message_id).first()
            if d.message_id
            else q.order_by(Message.id.desc()).first()
        )
        require(msg, "Select a message in this conversation", 422)
        return manual(db, msg, d.text, u)
    else:
        require(False, "Unknown action", 422)
    if d.action != "Read":
        db.add(
            Audit(
                action=d.action,
                detail="Conversation " + str(id),
                department=t.department,
            )
        )
    return {"ok": True}


def manual(db, msg, text, u):
    require(u.role == 1)
    require(DEMO or approved("reply"), "Live replies are disabled")
    text = text.strip()
    require(0 < len(text) <= 2000, "Enter a reply up to 2,000 characters", 422)
    from app.services.security import public_number, public_contact_request

    if msg.kind == "Comment":
        require(
            not public_contact_request(text),
            "Do not request phone numbers in public comments. Invite a private DM.",
            422,
        )
    if eng.context(db, msg)[2].platform == "YouTube":
        require(
            not public_number(text),
            "Keep phone numbers out of public YouTube replies. Direct the customer to Instagram DM.",
            422,
        )
    blocked = eng.unavailable(db, msg, msg.kind)
    require(not blocked, blocked, 409)
    thread = db.get(Thread, msg.thread)
    require(
        not db.query(Message)
        .filter(
            Message.event == msg.event,
            Message.kind == msg.kind,
            Message.sender != "Customer",
            Message.status.in_(
                [
                    "Sent",
                    "Delivery Verified",
                    "Sending",
                    "AI Generated",
                    "Queued",
                    "Review",
                ]
            ),
        )
        .first(),
        "Reply already sent, pending or awaiting verification",
        409,
    )
    try:
        m = add(
            db,
            Message(
                thread=msg.thread,
                event=msg.event,
                kind=msg.kind,
                sender="Human",
                body=seal(text),
                status="Preview" if DEMO else "Queued",
                reply_key=None if DEMO else eng.key(msg, msg.kind),
            ),
        )
    except IntegrityError:
        require(False, "Reply already submitted", 409)
    thread.owner = "Human"
    thread.updated = now()
    if not DEMO:
        queue(db, "reply", m.id)
    db.add(
        Audit(
            action="Reply · " + m.status,
            detail=f"{u.name} · message {msg.id} → {m.id}",
            department=thread.department,
        )
    )
    return {"status": m.status, "id": m.id}


@api.post("/comments/{id}/suggest")
def suggest(id: int, u=admin, db=DB):
    c = get(db, Comment, id)
    m = get(db, Message, c.message)
    require(m.body, "Content expired", 409)
    result = eng.classify(db, m, c, True)
    db.add(Audit(action="Comment analysis", detail=f"{u.name} · {id}"))
    return {"suggestion": result["customer_reply"], "source": result["source"]}


@api.post("/comments/{id}")
def moderation(id: int, d: Change, u=auth, db=DB):
    c = get(db, Comment, id)
    m = db.get(Message, c.message)
    t = access(db.get(Thread, m.thread), u)
    require(
        d.action
        in ["Approve", "Reject", "Hide", "Delete", "Restore", "Reply", "Escalate"],
        "Invalid action",
        422,
    )
    if d.action == "Reply":
        require(d.text, "Empty reply", 422)
        return manual(db, m, d.text, u)
    require(u.role == 1)
    require(c.status not in ["Deleted", "Queued"], "Unavailable", 409)
    action = (
        "Hide"
        if DEMO
        and d.action == "Approve"
        and c.category in ["Spam", "Abusive language", "Harassment", "Scam"]
        else d.action
    )
    if action in ("Hide", "Restore", "Delete"):
        require(
            DEMO or action in eng.actions(db, c, m),
            "Action unavailable for this comment",
            409,
        )
        require(action != "Delete" or d.consent, "Confirm permanent deletion", 422)
        from sqlalchemy import update

        require(
            db.execute(
                update(Comment)
                .where(
                    Comment.id == id,
                    Comment.status != "Queued",
                    Comment.visibility != "Deleted",
                )
                .values(status="Queued")
            ).rowcount,
            "Already submitted",
            409,
        )
    r = add(db, Review(comment=id, action=action, actor=u.name, authorized=True))
    if action == "Escalate":
        require(get(db, Dept, 2).enabled, "Complaints department disabled", 409)
        t.department = 2
        t.manual = True
        t.owner = "Human"
        t.status = "Open"
        c.status = r.result = "Escalated"
    elif action in ["Approve", "Reject"]:
        c.status = r.result = "Approved" if action == "Approve" else "Rejected"
    else:
        c.status = r.result = "Queued"
        queue(db, "moderate", r.id)
    db.add(Audit(action=action, detail="Comment " + str(id)))
    return {"status": c.status}


@api.post("/products")
def product(d: Change, u=admin, db=DB):
    require(d.text and len(d.text) <= 100, "Enter product name", 422)
    return {"id": add(db, Product(name=d.text)).id}


@api.post("/departments")
@api.put("/departments/{id}")
def department(d: Department, id: int | None = None, u=admin, db=DB):
    row = get(db, Dept, id) if id else Dept()
    if d.fallback:
        require(get(db, Dept, d.fallback).id != id, "Circular fallback", 422)
    for k, v in d.model_dump(exclude={"phone"}).items():
        setattr(row, k, v)
    if d.phone is not None:
        require(not d.phone or phone(d.phone), "Invalid number", 422)
        if not d.phone:
            row.optin = False
        row.phone = seal(phone(d.phone))
    db.add(Audit(action="Department saved", detail=d.name))
    return {"id": add(db, row).id}


@api.post("/departments/{id}/test")
def test(id: int, u=admin, db=DB):
    require(
        DEMO or approved("notify"), "Live notifications require ALLOW_WHATSAPP", 403
    )
    n = notification(db, get(db, Dept, id))
    return {"status": n.status, "preview": reveal(n.preview)}


class AutomationChange(Input):
    action: Literal["master", "test", "first", "switch", "cancel"]
    account: int | None = None
    kind: Literal["DM", "Comment"] | None = None
    enabled: bool = False


@api.post("/automation")
def configure_automation(d: AutomationChange, u=admin, db=DB):
    require(not DEMO, "Use a live connection", 409)
    cfg = db.get(Settings, 1)
    detail = f"{u.name} · {d.action}"
    if d.action == "master":
        cfg.automation = d.enabled
        detail += f" · {d.enabled}"
        if d.enabled:
            require(
                approved("reply") and cfg.enabled,
                "Enable analysis and live reply permission first",
                409,
            )
        for row in db.query(automation.ReplyChannel):
            if not d.enabled and row.test_text:
                row.test_text = ""
                row.result = "Test cancelled"
            if d.enabled:
                row.since = now()
    else:
        require(d.account and d.kind, "Select a channel", 422)
        a = get(db, Account, d.account)
        require(
            not a.demo and d.kind in automation.channels(a), "Unsupported channel", 409
        )
        row = automation.channel(db, a, d.kind)
        if d.action in ("test", "first"):
            require(
                cfg.automation and cfg.enabled,
                "Enable the master switch and analysis before testing",
                409,
            )
            automation.arm(db, a, d.kind, first_eligible=d.action == "first")
        elif d.action == "cancel":
            require(row and row.test_text, "No active test", 409)
            row.test_text = ""
            row.result = "Test cancelled"
        else:
            require(row and row.verified, "A verified test is required", 409)
            if d.enabled:
                require(
                    cfg.automation and cfg.enabled and a.status == "Connected",
                    "Enable automation and connect the account",
                    409,
                )
            row.enabled = d.enabled
            row.since = now()
        detail += f" · {a.platform} {d.kind} · {d.enabled}"
    db.add(Audit(action="Reply automation", detail=detail))
    return {"ok": True}


@api.post("/replies/{id}/retry")
def retry_reply(id: int, u=admin, db=DB):
    out = get(db, Message, id)
    require(
        not DEMO
        and out.status == "Failed"
        and not out.external
        and out.sender in ("AI", "Human")
        and out.kind in ("Comment", "DM"),
        "Only definitively failed replies can be retried",
        409,
    )
    src = db.query(Message).filter_by(event=out.event, sender="Customer").one()
    require(
        out.body
        and not db.query(Message)
        .filter(
            Message.event == out.event,
            Message.kind == out.kind,
            Message.sender != "Customer",
            Message.id > out.id,
        )
        .first(),
        "Expired or superseded reply",
        409,
    )
    blocked = eng.unavailable(db, src, out.kind)
    require(approved("reply") and not blocked, blocked or "Live replies disabled", 409)
    if out.sender == "AI":
        require(
            eng.automatic(db, src, out.kind)
            and automation.permitted(db, eng.context(db, src)[2], src, out.kind),
            "Channel paused or reply expired. Use a new verified test or reply manually.",
            409,
        )
    retry(db, "reply", id)
    out.status = "Queued"
    out.reply_key = eng.key(src, out.kind)
    out.error = ""
    db.add(Audit(action="Retry reply", detail=f"{u.name} · {id}"))
    return {"status": "Queued"}


@api.put("/settings")
def settings(d: Config, u=admin, db=DB):
    for k, v in d.model_dump(exclude_none=True).items():
        setattr(db.get(Settings, 1), k, v)
    db.add(Audit(action="AI settings saved", detail=u.name))
    return d


@api.post("/demo")
@api.post("/ai/analyze")
def demo(e: Incoming, request: Request, u=admin, db=DB):
    require(DEMO or request.url.path.endswith("analyze"))
    a = (
        db.query(Account)
        .filter_by(platform=e.platform, demo=DEMO, status="Connected")
        .first()
    )
    require(a, "Connect an account first", 409)
    if e.product:
        get(db, Product, e.product)
    result = process(db, a, e)
    if request.url.path.endswith("analyze"):
        db.rollback()
    return result


@api.post("/leads/{id}")
def lead_change(id: int, d: Change, u=auth, db=DB):
    l = access(get(db, Lead, id), u)
    if d.action == "Assign":
        require(u.role == 1)
        target = get(db, Dept, d.department)
        require(target.enabled, "Department disabled", 409)
        l.department = target.id
        l.status = "Assigned"
        thread = db.get(Thread, l.thread)
        thread.department = target.id
        thread.manual = True
        n = db.query(Notice).filter_by(lead=id).first()
        if (
            n
            and not n.external
            and n.status in ["Preview", "Failed", "Queued", "Draft", "Pending"]
        ):
            job = db.query(Job).filter(
                Job.kind == "notify", Job.target == n.id
            ).first()
            require(not job or job.state != "Running", "Delivery is in progress", 409)
            old = db.get(Dept, n.department)
            n.preview = seal(
                reveal(n.preview).replace(
                    "Department: " + old.name,
                    "Department: " + db.get(Dept, l.department).name,
                )
            )
            n.department = l.department
    elif d.action == "Retry":
        require(DEMO or approved("notify"), "WhatsApp sending is locked", 403)
        n = db.query(Notice).filter_by(lead=id).one()
        access(n, u)
        require(
            db.query(Job).filter_by(kind="notify", target=n.id).first() and not n.external,
            "Only unsent Meta notifications can be retried",
            409,
        )
        require(
            n.status == "Failed" and not n.error.startswith("Callback consent"),
            "Only eligible failed notifications can retry",
            409,
        )
        retry(db, "notify", n.id)
        n.external = ""
        n.error = ""
        n.status = "Queued"
    else:
        require(
            d.action
            in [
                "New",
                "Assigned",
                "In progress",
                "Contacted",
                "Resolved",
                "Converted",
                "Closed",
            ],
            "Invalid status",
            422,
        )
        l.status = d.action
    db.add(Audit(action=d.action, detail=l.code, department=l.department))
    return {"ok": True}


def retry(db, kind, id):
    j = db.query(Job).filter_by(kind=kind, target=id).with_for_update().one()
    require(j.state == "Failed", "Check job state before retry", 409)
    j.state = "Queued"
    j.due = now()
    j.attempts = 0


@api.post("/media")
def upload(file: UploadFile = File(...), u=admin, db=DB):
    data = file.file.read(100 * 1024 * 1024 + 1)
    require(len(data) <= 100 * 1024 * 1024, "Max 100 MB", 413)
    require(data, "The uploaded file is empty.", 422)
    if data[4:8] == b"ftyp" or file.content_type == "video/mp4":
        require(
            data[4:8] == b"ftyp" and data[8:12] != b"qt  ", "Choose an MP4 video.", 422
        )
        try:
            with av.open(
                BytesIO(data), format="mov", options={"enable_drefs": "0"}
            ) as clip:
                streams = clip.streams.video
                require(
                    streams and 0 < streams[0].width * streams[0].height <= 20000000,
                    "MP4 needs a video track up to 20 megapixels.",
                    422,
                )
                require(
                    next(clip.decode(video=0), None) is not None,
                    "No playable video frames. Export a new MP4.",
                    422,
                )
        except (av.FFmpegError, ValueError, OSError, OverflowError):
            require(
                False,
                "Cannot decode this video. Export a valid H.264 MP4 and retry.",
                422,
            )
        ext = ".mp4"
        kind = "video"
    else:
        try:
            im = Image.open(BytesIO(data), formats=["JPEG", "PNG", "WEBP"])
            if im.width * im.height > 20000000:
                raise ValueError()
            buf = BytesIO()
            im.convert("RGB").save(buf, "JPEG", quality=90)
            data = buf.getvalue()
        except Exception:
            require(False, "Choose a valid JPEG, PNG, WebP or MP4", 422)
        ext = ".jpg"
        kind = "image"
    name = uuid4().hex + ext
    (MEDIA / name).write_bytes(data)
    return fields(add(db, Media(file=name, kind=kind)), "kind")


@api.get("/media/{id}")
def file(id: int, u=admin, db=DB):
    return FileResponse(MEDIA / get(db, Media, id).file)


@api.head("/assets/{name}", include_in_schema=False)
@api.get("/assets/{name}")
def asset(name: str, sig: str, expires: int, reel: bool = False, db=DB):
    require(
        re.fullmatch(r"[a-f0-9]{32}\.(?:jpg|mp4)", name)
        and re.fullmatch(r"[a-f0-9]{64}", sig)
        and datetime.now().timestamp() < expires <= datetime.now().timestamp() + 7200
        and (not reel or name.endswith(".mp4"))
        and hmac.compare_digest(
            sig, digest(("reel:" if reel else "") + name + str(expires))
        )
        and db.query(Media).filter_by(file=name).first()
    )
    path = (MEDIA / "reels" if reel else MEDIA) / name
    require(path.is_file() and not path.is_symlink(), "Media unavailable", 404)
    return FileResponse(
        path,
        media_type="video/mp4" if name.endswith(".mp4") else "image/jpeg",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        },
    )


def schedule_time(value):
    try:
        when = datetime.fromisoformat(value)
        require(
            when.tzinfo is not None,
            "Include a timezone offset such as +05:30 for IST.",
            422,
        )
        utc = when.astimezone(UTC)
        require(
            utc > datetime.now(UTC),
            "Choose a future time in IST. The selected time has passed.",
            422,
        )
        return utc.isoformat()
    except (ValueError, OverflowError):
        require(False, "Invalid schedule date or timezone.", 422)


def check_publish_access(a):
    if DEMO:
        return
    required = {
        "Instagram": "instagram_content_publish",
        "Facebook": "pages_manage_posts",
        "YouTube": "https://www.googleapis.com/auth/youtube.upload",
    }
    require(
        a.status == "Connected" and not a.demo and a.token and a.platform in required,
        "Reconnect the selected account before publishing.",
        409,
    )
    require(
        required[a.platform] in (a.permissions or "").replace(",", " ").split(),
        f"Reconnect {a.platform} and grant publishing permission.",
        403,
    )
    require(
        not a.expires or a.expires > now() or (a.platform == "YouTube" and a.refresh),
        f"{a.platform} authorization expired. Reconnect the account.",
        409,
    )


@api.post("/posts")
def publish(d: Publish, u=admin, db=DB):
    if not DEMO and not d.hold:
        require(
            d.intent == ("schedule" if d.due else "now"),
            "Choose Publish Now or Schedule Post explicitly.",
            403,
        )
        require(
            "request" in d.model_fields_set, "A unique submission ID is required.", 422
        )
    require(
        d.hold or DEMO or approved("publish"),
        "Publishing locked. Approve publishing before enabling ALLOW_PUBLISH.",
        403,
    )
    require(
        len(",".join(d.tags)) <= 500 and all(t.strip() for t in d.tags),
        "Check YouTube tags (500 characters total)",
        422,
    )
    require(
        len(set([d.media, *d.additional])) == len(d.additional) + 1,
        "Choose distinct carousel items",
        422,
    )
    old = db.query(Post).filter_by(request=d.request).first()
    if old:
        return {"id": old.id, "duplicate": True}
    if DEMO:
        require(
            not any(
                env(key)
                for key in (
                    "META_APP_ID",
                    "FACEBOOK_PAGE_ACCESS_TOKEN",
                    "INSTAGRAM_ACCESS_TOKEN",
                    "GOOGLE_CLIENT_ID",
                    "YOUTUBE_REFRESH_TOKEN",
                )
            ),
            "Live credentials detected. Switch to live mode before publishing.",
            409,
        )
    if d.product:
        get(db, Product, d.product)
    media = get(db, Media, d.media) if d.media else None
    require(media or d.caption, "Enter a caption or choose media", 422)
    due = schedule_time(d.due) if d.due else ("" if d.hold else now())
    post = add(
        db,
        Post(
            **d.model_dump(
                exclude={"accounts", "due", "hold", "intent", "facebook_reel"}
            )
        ),
    )
    for id in set(d.accounts):
        a = get(db, Account, id)
        require(
            a.demo == DEMO and a.status == "Connected" and a.platform != "WhatsApp",
            "Account unavailable",
            422,
        )
        if d.additional:
            require(
                a.platform == "Instagram",
                "Carousels require an Instagram-only selection",
                422,
            )
        if a.platform == "Instagram":
            require(
                DEMO or MEDIA_BASE.startswith("https://"),
                "Configure a public HTTPS media URL for Instagram",
                422,
            )
            require(media, "Instagram needs an image or video", 422)
            require(len(d.caption) <= 2200, "Instagram caption too long", 422)
            for item in [media] + [get(db, Media, i) for i in d.additional]:
                if item.kind != "image":
                    continue
                with Image.open(MEDIA / item.file) as im:
                    require(
                        0.8 <= im.width / im.height <= 1.91
                        and (MEDIA / item.file).stat().st_size <= 8388608,
                        "Instagram needs a JPEG up to 8 MB, ratio 4:5 to 1.91:1",
                        422,
                    )
        if a.platform == "YouTube":
            require(
                media
                and media.kind == "video"
                and d.title
                and not set("<>").intersection(d.title + d.description + d.caption),
                "YouTube needs video and title",
                422,
            )
        reel = a.platform == "Facebook" and d.facebook_reel
        require(
            not reel or (media and media.kind == "video"),
            "Facebook Reels require video.",
            422,
        )
        pub = add(
            db, Publication(post=post.id, account=id, due=due, facebook_reel=reel)
        )
        if d.hold:
            pub.status = "Awaiting approval"
        else:
            pub.authorized_at = now()
            if not d.due and not DEMO:
                pub.status = "Queued"
            queue(db, "publish", pub.id, due=due)
        db.add(
            Audit(
                action="Saved for approval"
                if d.hold
                else "Post scheduled"
                if d.due
                else "Post queued",
                platform=a.platform,
                detail=d.caption[:70],
            )
        )
    return {"id": post.id}


@api.post("/posts/{id}")
def post_change(id: int, d: Change, u=admin, db=DB):
    j = db.query(Job).filter_by(key=f"publish:{id}").with_for_update().first()
    p = db.get(Publication, id, with_for_update=True)
    require(p, "Post not found", 404)
    if d.action == "Cancel":
        if p.status != "Awaiting approval":
            require(j and j.state == "Queued", "Already processed", 409)
            j.state = "Cancelled"
        p.status = "Cancelled"
    elif d.action == "Change time":
        require(
            not j and p.status == "Awaiting approval",
            "Only pending posts can be retimed.",
            409,
        )
        p.due = schedule_time(d.text)
    elif d.action == "Approve":
        require(
            not DEMO and approved("publish"),
            "Publishing is locked. No job was created.",
            403,
        )
        require(
            not j and p.status == "Awaiting approval",
            "Already handled. Refresh Scheduled Posts.",
            409,
        )
        check_publish_access(get(db, Account, p.account))
        p.authorized_at = now()
        p.due = schedule_time(p.due) if p.due else now()
        p.status = "Scheduled"
        queue(db, "publish", p.id, due=p.due)
        db.add(Audit(action="Publishing approved", detail=f"Publication {p.id}"))
    elif d.action == "Retry":
        require(DEMO or approved("publish"), "Publishing is locked.", 403)
        require(
            DEMO or (p.authorized_at and p.status == "Failed" and not p.published),
            "Only failed authorized attempts may retry.",
            409,
        )
        check_publish_access(get(db, Account, p.account))
        retry(db, "publish", id)
        p.status = "Queued"
        p.error = ""
    else:
        require(False, "Invalid action", 422)
    return {"ok": True}
