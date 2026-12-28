"""Read customer history across explicitly verified channel identities."""

from fastapi import Query
from app.models import (
    Customer,
    Thread,
    Message,
    Comment,
    CommentCase,
    Account,
    Dept,
    Product,
    Lead,
    Audit,
    Publication,
)
from app.routes.api import api, admin, auth, DB, get
from app.schemas import Input
from app.services.interests import identities, pending
from app.services.security import mask, require
from app.core.config import reveal


class Verification(Input):
    other: int
    independentlyVerified: bool


@api.post("/crm/customers/{id}/link")
def link(id: int, d: Verification, u=admin, db=DB):
    require(
        d.independentlyVerified and d.other != id,
        "Verify ownership on both channels first",
        422,
    )
    rows = (
        db.query(Customer)
        .filter(Customer.id.in_([id, d.other]))
        .order_by(Customer.id)
        .with_for_update()
        .all()
    )
    require(len(rows) == 2, "Customer unavailable", 404)
    a, b = rows
    accounts = [db.get(Account, c.account) for c in rows]
    require(
        {v.platform for v in accounts} == {"Instagram", "Facebook"}
        and accounts[0].demo == accounts[1].demo,
        "Select one Instagram and one Facebook profile",
        422,
    )
    require(
        all(
            c.external
            and not c.external.startswith(("unavailable-", "expired-"))
            and len(identities(db, c)) == 1
            for c in rows
        ),
        "Identity missing or already linked",
        409,
    )
    b.verified_root = a.id
    db.add(
        Audit(
            action="Cross-platform identity confirmed",
            detail=f"Admin #{u.id} attested ownership of profiles #{a.id} and #{b.id}",
        )
    )
    return {"root": a.id}


@api.get("/crm/customers/{id}/history")
def profile(
    id: int,
    page: int = Query(1, ge=1),
    product: int | None = None,
    post: str = "",
    u=auth,
    db=DB,
):
    c = get(db, Customer, id)
    ids = identities(db, c) if u.role == 1 else [c.id]
    threads = db.query(Thread).filter(Thread.customer.in_(ids))
    if u.role != 1:
        threads = threads.filter(Thread.department == u.department)
    tids = [t.id for t in threads]
    require(bool(tids))
    products = dict(db.query(Product.id, Product.name))
    teams = dict(db.query(Dept.id, Dept.name))
    leads = db.query(Lead).filter(Lead.thread.in_(tids))
    if u.role != 1:
        leads = leads.filter(Lead.department == u.department)
    all_leads = {l.id: l for l in leads.order_by(Lead.id.desc())}
    events = (
        db.query(Message, Comment, CommentCase, Account)
        .join(Thread, Thread.id == Message.thread)
        .join(Customer, Customer.id == Thread.customer)
        .join(Account, Account.id == Customer.account)
        .outerjoin(Comment, Comment.message == Message.id)
        .outerjoin(CommentCase, CommentCase.comment == Comment.id)
        .filter(Message.thread.in_(tids), Message.sender == "Customer")
    )
    if u.role != 1:
        events = events.filter(
            (Message.interest_lead == None)
            | Message.interest_lead.in_(all_leads.keys()),
            (CommentCase.id == None) | (CommentCase.department == u.department),
        )
    if product:
        events = events.filter(Message.interest_product == product)
    if post:
        events = events.filter(Comment.post == post)
    history = []
    count = 0
    first = latest = None
    interests = {
        l.product for l in all_leads.values() if l.product and l.intent == "Sales"
    }
    for m, cm, case, a in events.order_by(Message.id.desc()).yield_per(100):
        count += 1
        when = m.source_time or m.created
        first = min(first or when, when)
        latest = max(latest or when, when)
        if m.interest_product and m.intent == "Sales":
            interests.add(m.interest_product)
        if not (page - 1) * 30 < count <= page * 30:
            continue
        lead = all_leads.get(m.interest_lead)
        url = m.post_url or ""
        if cm and cm.post and not url:
            pub = (
                db.query(Publication).filter_by(account=a.id, external=cm.post).first()
            )
            if pub:
                url = pub.url
        history.append(
            dict(
                id=m.id,
                platform=a.platform,
                kind=m.kind,
                time=when,
                text=mask(reveal(m.body)),
                intent=m.intent,
                product=products.get(m.interest_product, "Unknown Product"),
                lead=lead.code if lead else "",
                post=cm.post if cm else "",
                url=url,
                external=m.external,
                ticket=case.parent or case.id
                if case and case.kind == "Complaint"
                else None,
                status=lead.status if lead else case.status if case else m.status,
                consent=m.interest_consent or "unknown",
            )
        )
    return dict(
        ids=ids,
        first=first,
        latest=latest,
        total=count,
        products=len(interests),
        history=history,
        leads=[
            dict(
                code=l.code,
                product=products.get(l.product) or l.product_text or "Unknown Product",
                status=l.status,
                intent=l.intent,
                department=teams.get(l.department, "Unassigned"),
                pending=pending(l),
                created=l.created,
            )
            for l in all_leads.values()
        ],
    )
