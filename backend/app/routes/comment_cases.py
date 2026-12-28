from collections import Counter
from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import Body, Query
from pydantic import Field, HttpUrl
from sqlalchemy.orm import aliased

from app.core.config import approved, reveal
from app.models import (
    Account,
    Audit,
    Comment,
    CommentCase,
    Customer,
    Dept,
    Message,
    Product,
    Settings,
    Thread,
    now,
)
from app.routes.api import DB, admin, api, auth, get
from app.routes.crm import label
from app.schemas import Input
from app.services.comment_intake import Policy
from app.services.security import mask, masked, public_number, require


class CatalogueDetails(Input):
    price: str = Field(default="", pattern=r"^(?:[0-9]{1,6}(?:\.[0-9]{1,2})?)?$")
    currency: str = Field(default="INR", pattern=r"^[A-Z]{3}$")
    description: str = Field(default="", max_length=800)
    url: HttpUrl | None = None
    image: HttpUrl | None = None


@api.put("/products/{id}/details")
def catalogue(id: int, d: CatalogueDetails, u=admin, db=DB):
    for url in (d.url, d.image):
        require(
            not url
            or (url.scheme == "https" and not url.username and not url.password),
            "Use HTTPS without credentials",
            422,
        )
    product = get(db, Product, id)
    product.details = {**(product.details or {}), **d.model_dump(mode="json")}
    db.add(
        Audit(action="Product details updated", detail=f"Product #{id} · admin #{u.id}")
    )
    return product.details


@api.get("/comment-policy")
def policy(u=admin, db=DB):
    cfg = db.get(Settings, 1)
    return dict(
        policy=Policy(**(cfg.comment_policy or {})),
        private=cfg.private,
        hide=cfg.auto_hide and approved("moderate"),
        whatsapp=approved("notify"),
    )


@api.post("/comment-policy")
def save(d: Policy, u=admin, db=DB):
    require(
        not public_number(d.signature + d.englishApology),
        "Remove contact details from templates",
        422,
    )
    cfg = db.get(Settings, 1)
    old = cfg.comment_policy or {}
    d.callbackSince = (
        (old.get("callbackSince") or now())
        if old.get("callbackDM") and d.callbackDM
        else now()
        if d.callbackDM
        else ""
    )
    d.deleteCategories = sorted(set(d.deleteCategories))
    if d.deleteViolations:
        require(
            bool(d.deleteCategories),
            "Select at least one permanent deletion category",
            422,
        )
        if "Negative product feedback" in d.deleteCategories:
            require(
                any(k.strip() for k in d.feedbackScope.split(",")),
                "Specify the eligible post or Reel IDs",
                422,
            )
        unchanged = (
            old.get("feedbackScope", "") == d.feedbackScope
            and old.get("deleteViolations")
            and sorted(old.get("deleteCategories", [])) == d.deleteCategories
            and old.get("threshold") == d.threshold
        )
        d.deleteSince = (old.get("deleteSince") if unchanged else None) or now()
    else:
        d.deleteSince = ""
    if d.deleteViolations or old.get("deleteViolations"):
        db.add(
            Audit(
                action="Automatic deletion policy",
                detail=f"Admin #{u.id} · "
                + (", ".join(d.deleteCategories) if d.deleteViolations else "Off"),
            )
        )
    cfg.comment_policy = d.model_dump()
    if old.get("feedbackTrial") and d.deleteViolations:
        cfg.comment_policy = {
            **cfg.comment_policy,
            "feedbackTrial": old["feedbackTrial"],
        }
    db.add(Audit(action="Comment policy saved", detail=f"Admin #{u.id}"))
    return policy(u, db)


class Ticket(Input):
    status: Literal[
        "New", "Pending Information", "Assigned", "In Progress", "Resolved", "Closed"
    ]
    department: int | None = None


@api.post("/complaints/{id}")
def update_ticket(id: int, d: Ticket, u=auth, db=DB):
    row = get(db, CommentCase, id)
    require(
        row.kind == "Complaint"
        and row.parent is None
        and (u.role == 1 or row.department == u.department)
    )
    if d.department:
        require(u.role == 1 and get(db, Dept, d.department).enabled)
        row.department = d.department
    require(d.status != "Assigned" or row.department, "Select a department", 422)
    row.status = d.status
    row.resolved = (
        (row.resolved or now()) if row.status in ("Resolved", "Closed") else ""
    )
    db.add(
        Audit(
            action="Complaint " + d.status,
            detail=f"Case #{id} · user #{u.id}",
            department=row.department,
        )
    )
    return dict(status=row.status, resolved=row.resolved)


@api.get("/comment-cases")
@api.post("/comment-cases/search")
def cases(
    kind: str = "",
    platform: str = "",
    product: str = "",
    status: str = "",
    department: str = "",
    search: str = Body("", max_length=100, embed=True),
    start: date | None = None,
    end: date | None = None,
    page: int = Query(1, ge=1),
    oldest: bool = False,
    u=auth,
    db=DB,
):
    private = aliased(Message)
    q = (
        db.query(
            CommentCase, Comment, Message, Customer, Account, Product, Dept, private
        )
        .join(Comment, Comment.id == CommentCase.comment)
        .join(Message, Message.id == Comment.message)
        .join(Thread, Thread.id == CommentCase.thread)
        .join(Customer, Customer.id == Thread.customer)
        .join(Account, Account.id == Customer.account)
        .outerjoin(Product, Product.id == Comment.product)
        .outerjoin(Dept, Dept.id == CommentCase.department)
        .outerjoin(private, private.id == CommentCase.private_message)
    )
    if u.role != 1:
        q = q.filter(CommentCase.department == u.department)
    if platform:
        q = q.filter(Account.platform == platform)
    if department:
        q = q.filter(Dept.name == department)
    if status:
        q = q.filter(CommentCase.status == status)
    if kind:
        q = q.filter(CommentCase.kind == kind, CommentCase.parent.is_(None))
    totals = Counter()
    products = Counter()
    teams = Counter()
    rows = []
    count = 0
    for r, c, m, cust, a, prod, dep, dm in q.order_by(
        CommentCase.id.asc() if oldest else CommentCase.id.desc()
    ).yield_per(100):
        day = (
            datetime.fromisoformat(r.created)
            .astimezone(ZoneInfo("Asia/Kolkata"))
            .date()
        )
        if start and day < start or end and day > end:
            continue
        name = label(cust, a)
        title = prod.name if prod else "Unknown Product"
        if product.casefold() not in title.casefold():
            continue
        mobile = (
            (
                r.phone
                or (
                    cust.phone
                    if r.kind == "Complaint" and cust.consent == "yes"
                    else ""
                )
            )
            if r.consent != "no" and cust.consent != "no"
            else ""
        )
        if (
            search
            and search.casefold()
            not in " ".join(
                [
                    name,
                    cust.username or "",
                    title,
                    r.category,
                    masked(mobile),
                    reveal(mobile) if u.role == 1 else "",
                ]
            ).casefold()
        ):
            continue
        team = dep.name if dep else "Unassigned"
        state = dm.status if dm else ""
        totals.update(
            [
                "Comments",
                c.visibility or "Visible",
                (m.decision or {}).get("sentiment", "neutral"),
                c.category,
            ]
        )
        if c.status in ("Review", "Failed"):
            totals["Moderation " + c.status] += 1
        if not r.parent:
            totals.update([r.kind, r.status])
            if r.kind == "Lead":
                totals[a.platform + " leads"] += 1
                if dep:
                    totals["Routed leads"] += 1
                if r.context.get("existing"):
                    totals["Returning leads"] += 1
            if r.kind in ("Lead", "Complaint"):
                products[title] += 1
                teams[team] += 1
        if dm and dm.error and state in ("Draft", "Failed", "Review", "Sent"):
            totals["Manual follow-up"] += 1
        if dm and r.kind == "Complaint":
            totals["Apology · " + state] += 1
        if (
            r.kind in ("Lead", "Complaint")
            and r.status not in ("Closed", "Resolved", "Declined", "Confirmed")
            and state not in ("Delivered", "Read", "Delivery Verified")
        ):
            totals["Follow-up"] += 1
        count += 1
        if not (page - 1) * 20 < count <= page * 20:
            continue
        public = (
            db.query(Message)
            .filter(
                Message.event == m.event,
                Message.kind == "Comment",
                Message.sender != "Customer",
            )
            .order_by((Message.external != "").desc(), Message.id.desc())
            .first()
        )
        rows.append(
            dict(
                id=r.id,
                parent=r.parent,
                kind=r.kind,
                name=name,
                username=cust.username,
                platform=a.platform,
                platformId=cust.external if u.role == 1 else "",
                thread=r.thread,
                lead=r.lead,
                phone=masked(mobile),
                consent="no" if cust.consent == "no" else r.consent,
                category=r.category,
                priority=r.priority,
                team=team,
                product=title,
                productId=c.product,
                details=prod.details if prod else None,
                caption=r.context.get("caption", ""),
                post=c.post,
                url=r.context.get("url", ""),
                comment=c.id,
                external=m.external,
                text=mask(reveal(m.body)),
                created=r.created,
                updated=r.updated,
                time=m.source_time,
                status=r.status,
                resolved=r.resolved,
                visibility=c.visibility,
                moderation=c.status,
                reason=c.reason,
                confidence=c.confidence,
                intent=m.intent,
                language=m.language,
                sentiment=(m.decision or {}).get("sentiment"),
                dm=mask(reveal(dm.body)) if dm else "",
                publicStatus=public.status if public else "Not submitted",
                publicError=mask(public.error if public else m.error),
                followUp=bool(
                    dm and state in ("Draft", "Review", "Failed", "Sent") and dm.error
                ),
                dmStatus=state,
                dmError=mask(dm.error) if dm else "",
                provider=r.context.get("source"),
            )
        )
    return dict(rows=rows, total=count, totals=totals, products=products, teams=teams)
