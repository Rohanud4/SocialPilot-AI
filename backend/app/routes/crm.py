"""Contact and lead directory. Never send unmasked phone numbers to staff."""

import csv
import io
from collections import Counter
from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field
from sqlalchemy import func

from app.core.config import reveal, seal
from app.models import (
    Account,
    Audit,
    Consent,
    Customer,
    Dept,
    Job,
    Lead,
    Message,
    Notice,
    Product,
    Thread,
)
from app.routes.api import DB, admin, api, auth, get
from app.schemas import Input
from app.services.interests import pending
from app.services.notification import blockers, cancel_pending
from app.services.security import mask, phone, require


class Filters(Input):
    mode: Literal["contacts", "leads"] = "contacts"
    search: str = ""
    platform: str = ""
    department: int | None = None
    start: date | None = None
    end: date | None = None
    status: str = ""
    source: Literal["", "DM", "Comment"] = ""
    product: str = ""
    oldest: bool = False
    page: int = Field(default=1, ge=1)
    size: int = Field(default=15, ge=1, le=100)


class ContactEdit(Input):
    name: str = Field(max_length=100)
    phone: str | None = None
    consent: Literal["keep", "grant", "revoke"] = "keep"


def label(c, a):
    if c.contact_name:
        return c.contact_name
    if c.name and c.name != "Unavailable":
        return c.name
    return f"{a.platform} customer #{c.id}"


def directory(db, u, d):
    require(not d.start or not d.end or d.start <= d.end, "Invalid date range", 422)
    latest = (
        db.query(Lead.thread, func.max(Lead.id).label("last"))
        .group_by(Lead.thread)
        .subquery()
    )
    q = (
        db.query(Customer, Account, Thread, Lead, Notice)
        .join(Account, Account.id == Customer.account)
        .join(Thread, Thread.customer == Customer.id)
    )
    if d.mode == "contacts":
        q = q.outerjoin(latest, latest.c.thread == Thread.id).outerjoin(
            Lead, Lead.id == latest.c.last
        )
    else:
        q = q.join(Lead, Lead.thread == Thread.id)
    q = q.outerjoin(Notice, Notice.lead == Lead.id)
    if d.mode == "contacts":
        q = q.filter(Customer.phone != "")
    if d.platform:
        q = q.filter(Account.platform == d.platform)
    if u.role != 1:
        if u.role != 2 or not u.department:
            return []
        q = q.filter(
            Thread.department == u.department,
            (Lead.id == None) | (Lead.department == u.department),
        )
    consent_dates = dict(
        db.query(Consent.customer, func.max(Consent.created))
        .group_by(Consent.customer)
        .all()
    )
    departments = {v.id: v for v in db.query(Dept)}
    products = {v.id: v.name for v in db.query(Product)}
    sources = dict(
        db.query(Message.event, Message.kind)
        .join(Lead, Lead.event == Message.event)
        .filter(Message.sender == "Customer")
        .all()
    )
    related = (
        {
            lid
            for (lid,) in db.query(Message.interest_lead).filter_by(
                sender="Customer", kind=d.source
            )
            if lid
        }
        if d.source
        else set()
    )
    out = []
    stats = {}
    for tid, first, last, count, products_count, first_event in (
        db.query(
            Message.thread,
            func.min(Message.created),
            func.max(Message.created),
            func.count(Message.id),
            func.count(func.distinct(Message.interest_product)),
            func.min(Message.event),
        )
        .filter(Message.sender == "Customer")
        .group_by(Message.thread)
    ):
        stats[tid] = dict(
            first=first,
            latest=last,
            interactions=count,
            interests=products_count,
            firstEvent=first_event,
        )
    for c, a, t, l, n in q.order_by(
        (Lead.id if d.mode == "leads" else Thread.updated).desc(), Customer.id.desc()
    ):
        number = phone(reveal(c.phone)) if c.phone and c.consent != "no" else ""
        if d.mode == "contacts":
            if not number:
                continue
            if (t.pending or t.intake != "Completed") and not (
                l and l.status == "Pending Consent"
            ):
                l = n = None
        stamp = l.created if d.mode == "leads" else t.updated
        when = datetime.fromisoformat(stamp).astimezone(ZoneInfo("Asia/Kolkata"))
        if d.start and when.date() < d.start or d.end and when.date() > d.end:
            continue
        dep = (
            l.department
            if d.mode == "leads"
            else t.department or (l.department if l else None)
        )
        intake = (
            "Awaiting consent" if l and pending(l) else "Completed" if l else t.intake
        )
        if intake == "New inquiry" and number:
            intake = (
                "Awaiting consent" if c.consent != "yes" else "Collecting information"
            )
        status = l.status if l else intake
        if d.department and dep != d.department or d.status and status != d.status:
            continue
        username = c.username or (
            c.name
            if c.name != "Unavailable"
            and (a.platform == "Instagram" or c.name.startswith("@"))
            else ""
        )
        state = n.status if n else ""
        if state in ("Accepted", "Draft", "Queued"):
            state = "Pending"
        if state == "Read":
            state = "Delivered"
        error = n.error if n else ""
        if n and n.status == "Pending" and db.query(Job.id).filter_by(
            kind="notify", target=n.id
        ).first():
            error = blockers(db, departments[n.department], l) or error
        if state == "Pending" and error and n and not n.external:
            state = "Pending Configuration"
        item = dict(
            history=stats.get(t.id, {}),
            returning=bool(
                c.verified_root
                or (l and stats.get(t.id, {}).get("firstEvent", l.event) != l.event)
                or (not l and stats.get(t.id, {}).get("interactions", 0) > 1)
            ),
            source=sources.get(l.event, "") if l else "",
            intake=intake,
            summary=l.summary if l else t.summary,
            id=c.id,
            name=label(c, a),
            editName=c.contact_name,
            username=username,
            platform=a.platform,
            phone=number,
            consent="unknown" if l and pending(l) and c.consent != "no" else c.consent,
            consentAt=consent_dates.get(c.id),
            language=((l.capture or {}).get("language") if l else None) or c.language,
            platformCustomerId=c.external if u.role == 1 else "",
            captureStage="HUMAN_HANDOVER"
            if t.owner != "AI"
            else (t.capture or {}).get("stage", ""),
            qualifiedAt=(l.capture or {}).get("consentAt") if l else None,
            product=products.get(l.product if l else t.product)
            or (l.product_text if l else t.product_text),
            query=mask(l.query if l else t.query or t.last),
            department=dep,
            team=departments[dep].name if dep else "",
            lead=l.id if l else None,
            code=l.code if l else "",
            thread=t.id,
            status=status,
            whatsapp=state,
            reason=error,
            created=stamp,
            ist=when.strftime("%d/%m/%Y %I:%M %p IST"),
            intent=l.intent if l else t.pending,
        )
        if (
            d.search
            and d.search.casefold()
            not in " ".join(str(v) for v in item.values()).casefold()
        ):
            continue
        if (
            d.source
            and item["source"] != d.source
            and item["lead"] not in related
            or d.product
            and d.product.casefold() not in (item["product"] or "").casefold()
        ):
            continue
        out.append(item)
    if d.oldest:
        out.reverse()
    return out


@api.post("/crm/search")
def search(d: Filters, u=auth, db=DB):
    rows = directory(db, u, d)
    start = (d.page - 1) * d.size
    page = rows[start : start + d.size]
    viewed = [str(row["id"]) for row in page if row["phone"]]
    if viewed:
        db.add(
            Audit(
                action="CRM phone access",
                detail=f"User #{u.id} · customer IDs " + ",".join(viewed),
                department=u.department,
            )
        )
    result = dict(total=len(rows), rows=page)
    if d.mode == "leads":
        result["counts"] = Counter(
            v
            for item in rows
            for v in (item["source"], item["platform"], item["status"])
            if v
        )
        result["byProduct"] = Counter(
            item["product"] or "Unknown Product" for item in rows
        )
    return result


@api.post("/crm/export")
def export(d: Filters, u=admin, db=DB):
    rows = directory(db, u, d)
    keys = [
        "name",
        "username",
        "platform",
        "phone",
        "consent",
        "product",
        "query",
        "team",
        "code",
        "status",
        "intake",
        "intent",
        "summary",
        "whatsapp",
        "ist",
    ]
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, quoting=csv.QUOTE_ALL)
    writer.writerow(keys)
    for row in rows:
        values = [str(row[k]) for k in keys]
        writer.writerow(
            [
                "'" + s
                if s.lstrip().startswith(("=", "+", "-", "@"))
                or s.startswith(("\t", "\r", "\n"))
                else s
                for s in values
            ]
        )
    db.add(Audit(action="CRM export", detail=f"Admin #{u.id} · {len(rows)} {d.mode}"))
    return {"csv": stream.getvalue()}


@api.put("/crm/contacts/{id}")
def update_contact(id: int, d: ContactEdit, u=admin, db=DB):
    c = get(db, Customer, id)
    c.contact_name = d.name
    if d.consent == "grant":
        number = phone(d.phone or "")
        require(number, "Enter a valid number including country code", 422)
        if c.phone and reveal(c.phone) != number:
            cancel_pending(db, c)
        c.phone = seal(number)
        c.consent = "yes"
    elif d.consent == "revoke":
        cancel_pending(db, c)
        c.phone = ""
        c.consent = "no"
    else:
        require(not d.phone, "Confirm consent before changing a number", 422)
    if d.consent != "keep":
        db.add(Consent(customer=c.id, decision=c.consent, source=f"Admin #{u.id}"))
    db.add(
        Audit(
            action="Contact updated",
            detail=f"Admin #{u.id} · customer #{c.id} · {d.consent}",
        )
    )
    return {"ok": True}
