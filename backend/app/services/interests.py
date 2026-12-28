"""Customer-scoped product leads. A phone number never establishes identity."""

from app.models import (
    Audit,
    Comment,
    CommentCase,
    Customer,
    Lead,
    Message,
    Publication,
    Thread,
    now,
)
from app.services.security import add, mask

CLOSED = ("Closed", "Resolved", "Converted", "Declined")


def identities(db, c):
    root = c.verified_root or c.id
    return [
        i
        for (i,) in db.query(Customer.id).filter(
            (Customer.id == root) | (Customer.verified_root == root)
        )
    ]


def find(x):
    # The thread is already locked by memory. Serialize linked channels on the root.
    db = x.db
    root = x.c.verified_root or x.c.id
    db.query(Customer.id).filter_by(id=root).with_for_update().one()
    ids = identities(db, x.c)
    q = (
        db.query(Lead)
        .join(Thread, Thread.id == Lead.thread)
        .filter(
            Thread.customer.in_(ids),
            Lead.intent == "Sales",
            Lead.status.notin_(CLOSED),
            Lead.product == (x.product.id if x.product else None),
        )
    )
    if not x.product:
        if x.comment:
            if not x.e.post:
                return None
            q = (
                q.join(Message, Message.interest_lead == Lead.id)
                .join(Comment, Comment.message == Message.id)
                .filter(Comment.post == x.e.post, Message.thread == x.th.id)
            )
        else:
            q = q.filter(Lead.thread == x.th.id)
            if x.label:
                q = q.filter(Lead.product_text == x.label)
            elif not x.cont:
                return None
    match = q.order_by(Lead.id.desc()).first()
    if not match and x.comment and x.e.post and x.product:
        # Resolve a previously unknown post only with an explicit catalogue
        # association on its publication, never from a passing mention.
        from app.models import Post

        linked = (
            db.query(Publication)
            .join(Post, Post.id == Publication.post)
            .filter(
                Publication.account == x.a.id,
                Publication.external == x.e.post,
                Post.product == x.product.id,
            )
            .first()
        )
        if linked:
            candidates = (
                db.query(Lead)
                .join(Message, Message.interest_lead == Lead.id)
                .join(Comment, Comment.message == Message.id)
                .filter(
                    Lead.thread == x.th.id,
                    Lead.intent == "Sales",
                    Lead.status.notin_(CLOSED),
                    Lead.product.is_(None),
                    Comment.post == x.e.post,
                )
                .all()
            )
            if len(candidates) == 1:
                match = candidates[0]
                match.product = x.product.id
                match.product_text = x.product.name
                match.capture = {
                    **(match.capture or {}),
                    "pendingProductConsent": True,
                    "productConsent": "unknown",
                }
                for m, c in (
                    db.query(Message, Comment)
                    .join(Comment, Comment.message == Message.id)
                    .filter(Message.interest_lead == match.id, Comment.post == x.e.post)
                ):
                    m.interest_product = c.product = x.product.id
                    row = db.query(CommentCase).filter_by(comment=c.id).first()
                    if row:
                        row.context = {**row.context, "product": x.product.id}
    return match


def pending(lead):
    return bool(lead and (lead.capture or {}).get("pendingProductConsent"))


def covered(x, lead):
    return bool(
        lead
        and lead.thread == x.th.id
        and not pending(lead)
        and x.c.consent == "yes"
        and x.c.phone
        and (lead.capture or {}).get("productConsent") == "yes"
    )


def known(x):
    return bool(
        x.c.external and not x.c.external.startswith(("unavailable-", "expired-"))
    )


def sales(x):
    return (
        x.e.platform in ("Instagram", "Facebook")
        and x.intent == "Sales"
        and not x.c.external.startswith(("unavailable-", "expired-"))
    )


def register(x, department, explicit=False, *, inquiry=False):
    if not sales(x):
        return None
    lead = find(x)
    returning = (
        x.returning
        and (x.c.phone or x.product)
        and x.c.consent != "no"
        and (
            x.comment
            or x.product
            and not x.number
            and not x.short
            and x.policy.recognition
        )
    )
    if not lead and (
        inquiry or explicit or returning or len(identities(x.db, x.c)) > 1
    ):
        lead = add(
            x.db,
            Lead(
                thread=x.th.id,
                event=x.event.id,
                product=x.product.id if x.product else None,
                department=department,
                product_text=x.label,
                query=mask(x.e.text)[:400],
                summary=mask(x.e.text)[:300],
                status="New" if explicit else "Pending Consent",
                intent="Sales",
                capture={
                    "pendingProductConsent": not explicit,
                    "productConsent": "yes" if explicit else "unknown",
                },
            ),
        )
        x.db.add(
            Audit(
                action="Product inquiry recorded",
                detail=lead.code,
                department=department,
                platform=x.a.platform,
            )
        )
    if lead:
        if explicit and lead.thread == x.th.id:
            confirm(lead)
        x.interest = lead
        lead.updated = now()
    return lead


def confirm(lead):
    if lead.status == "Pending Consent":
        lead.status = "New"
    lead.capture = {
        **(lead.capture or {}),
        "pendingProductConsent": False,
        "productConsent": "yes",
    }


def record(x):
    if x.e.platform not in ("Instagram", "Facebook"):
        return
    m = x.msg
    lead = getattr(x, "lead", None) or getattr(x, "interest", None)
    product = getattr(x, "product", None)
    m.interest_product = (
        product.id if product else x.comment.product if x.comment else None
    )
    m.interest_consent = "no" if x.c.consent == "no" else "unknown"
    if x.comment and x.e.post:
        pub = (
            x.db.query(Publication).filter_by(account=x.a.id, external=x.e.post).first()
        )
        if pub:
            m.post_url = pub.url
    if not lead:
        return
    m.interest_lead = lead.id
    if covered(x, lead):
        m.interest_consent = "yes"
    # Attach earlier, unqualified turns only within this particular inquiry.
    if x.dm and lead.thread == x.th.id and lead.intent == "Sales":
        earlier = (
            x.db.query(Message)
            .filter_by(thread=x.th.id, sender="Customer")
            .filter(Message.id < m.id)
            .order_by(Message.id.desc())
        )
        for turn in earlier:
            if (
                turn.interest_lead
                or turn.interest_product != m.interest_product
                or turn.intent != "Sales"
            ):
                break
            if turn.kind == "Comment":
                case = (
                    x.db.query(CommentCase)
                    .join(Comment, Comment.id == CommentCase.comment)
                    .filter(Comment.message == turn.id)
                    .first()
                )
                if case and case.lead != lead.id:
                    break
                if not m.interest_product and not case:
                    break
            turn.interest_lead = lead.id
