from collections import Counter
from app.schemas import CapturePolicy
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.config import BACKEND, BASE, DEMO, approved, env, reveal
from app.integrations.sync import permissions
from app.models import (
    Account,
    Audit,
    Comment,
    Customer,
    Dept,
    Lead,
    Job,
    Media,
    Message,
    Notice,
    Post,
    Product,
    Publication,
    Review,
    Settings,
    Thread,
)
from app.services import engagement as eng, automation
from app.services.facebook_publications import canonical, visibility
from app.services.security import mask, masked, safe_preview


def fields(o, keys):
    return {k: getattr(o, k) for k in ("id created updated " + keys).split()}


def snapshot(db, u, limit=100, offset=0):
    from app.services.notification import route_status
    hook = (env("META_WEBHOOK_BASE") or BASE).rstrip("/")
    admin = u.role == 1

    def rows(model):
        q = db.query(model)
        if model == Account:
            q = q.filter_by(demo=DEMO)
        if not admin and model in (Lead, Thread, Notice, Audit):
            q = (
                q.filter_by(department=u.department)
                if u.department
                else q.filter(False)
            )
        return q.order_by(model.id.desc()).offset(offset).limit(limit)

    def account(a):
        return dict(
            **fields(
                a,
                "platform name external avatar permissions expires synced status error stats demo",
            ),
            **permissions(a),
        )

    def contact(c):
        info = fields(c, "name language consent")
        if (
            c.name == "Unavailable"
            and db.get(Account, c.account).platform == "Facebook"
        ):
            info["name"] = f"Facebook customer #{c.id}"
            info["identityNote"] = "Facebook did not provide this sender’s profile."
        if db.get(Account, c.account).platform == "Facebook":
            latest = (
                db.query(Message)
                .join(Thread, Message.thread == Thread.id)
                .filter(
                    Thread.customer == c.id,
                    Message.sender == "Customer",
                    Message.decision["picture"].as_string() != "",
                )
                .order_by(Message.id.desc())
                .first()
            )
            info["picture"] = (
                (latest.decision or {}).get("picture", "") if latest else ""
            )
        return dict(
            **info,
            platform=db.get(Account, c.account).platform,
            phone=masked(c.phone),
            identity=mask(c.external),
        )

    def thread(t):
        return dict(
            **fields(t, "status department pending owner unread last product"),
            customer=contact(db.get(Customer, t.customer)),
        )

    def lead(l):
        n = db.query(Notice).filter_by(lead=l.id).first()
        return dict(
            **fields(l, "code status thread product query department intent"),
            customer=contact(db.get(Customer, db.get(Thread, l.thread).customer)),
            notification=n.status if n else "",
            error=n.error if n else "",
            preview=safe_preview(n.preview)
            if n and (admin or n.department == u.department)
            else "",
        )

    def publication(p, records):
        post = db.get(Post, p.post)
        platform = db.get(Account, p.account).platform
        instagram = platform == "Instagram"
        fb = platform == "Facebook"
        progress = None
        if instagram and p.status in (
            "Uploading",
            "Publishing",
            "Processing",
            "Queued",
        ):
            job = db.query(Job).filter_by(kind="publish", target=p.id).first()
            if job:
                from app.integrations.social import IG_MAX_CHECKS

                progress = dict(
                    attempt=job.attempts,
                    limit=IG_MAX_CHECKS,
                    next=job.due if job.state == "Queued" else "",
                    container=bool(p.container),
                )
        return dict(
            **fields(p, "post external status published due error url"),
            title=post.title,
            visibility=post.visibility,
            progress=progress,
            facebookVisibility=visibility(records)
            if fb and p.status == "Published"
            else "",
            providerStatus=(
                "Unpublished"
                if visibility(records) == "Facebook reports unpublished"
                else "Published by Facebook"
            )
            if fb and p.status == "Published"
            else "",
            facebookAliases=[v.external for v in records if v.id != p.id] if fb else [],
            accepted=bool(fb and p.external and not p.published),
            reel=bool(
                p.facebook_reel
                or (
                    instagram
                    and post.media
                    and not post.additional
                    and db.get(Media, post.media).kind == "video"
                )
            ),
            authorized=bool(p.authorized_at),
            accountName=db.get(Account, p.account).name,
            caption=post.caption,
            product=post.product,
            media=post.media,
            platform=db.get(Account, p.account).platform,
        )

    def comment(c):
        m = db.get(Message, c.message)
        t = db.get(Thread, m.thread)
        out = (
            db.query(Message)
            .filter_by(event=m.event, kind="Comment")
            .filter(Message.sender != "Customer", Message.status != "Draft")
            .order_by(Message.id.desc())
            .first()
        )
        a = eng.context(db, m)[2]
        pub = db.query(Publication).filter_by(account=a.id, external=c.post).first()
        post = db.get(Post, pub.post) if pub else None
        return dict(
            external=m.external,
            picture=(m.decision or {}).get("picture", ""),
            parent=(m.decision or {}).get("parent", "")
            or (
                (m.decision or {}).get("youtubeRoot", "")
                if (m.decision or {}).get("youtubeRoot") != m.external
                else ""
            ),
            permalink=(m.decision or {}).get("permalink", ""),
            intentLabel=eng.intent_label(c.category, m.intent, reveal(m.body)),
            nested=[
                dict(
                    external=child.external,
                    text=mask(reveal(child.body)),
                    timestamp=child.source_time,
                )
                for child in db.query(Message)
                .join(Thread, Thread.id == Message.thread)
                .join(Customer, Customer.id == Thread.customer)
                .filter(
                    Customer.account == a.id,
                    Message.sender == "Customer",
                    Message.decision["parent"].as_string() == m.external,
                )
            ]
            if admin and a.platform == "Facebook"
            else [],
            timestamp=m.source_time or m.created,
            visibility="Not returned by YouTube"
            if (m.decision or {}).get("youtubeMissing")
            else c.visibility,
            severity=eng.severity(c.category),
            sentiment=(m.decision or {}).get("sentiment", eng.sentiment(c.category)),
            suggestion=(m.decision or {}).get("customer_reply", ""),
            source=(m.decision or {}).get("source", ""),
            actions=eng.actions(db, c, m) if admin else [],
            blocked=eng.unavailable(db, m, m.kind),
            preview=(post.title or post.caption or "")[:200] if post else "",
            media=post.media if post and admin else None,
            url=pub.url
            if pub and pub.url
            else "https://www.youtube.com/watch?v=" + c.post
            if a.platform == "YouTube"
            else "",
            delivery=dict(
                **fields(out, "status error external source_time"),
                facebookReply=(out.decision or {}).get("facebookReply"),
            )
            if out
            else None,
            reply=mask(reveal(out.body)) if out else "",
            **fields(c, "category confidence reason action status product post"),
            thread=t.id,
            customer=contact(db.get(Customer, t.customer)),
            text=mask(reveal(m.body)),
            language=m.language,
            intent=m.intent,
            history=[
                r.created
                + " · "
                + r.actor
                + " · "
                + r.action
                + " · "
                + (r.result or "")
                for r in db.query(Review).filter_by(comment=c.id)
            ],
        )

    comments = (
        db.query(Comment)
        .join(Message, Message.id == Comment.message)
        .join(Thread, Thread.id == Message.thread)
    )
    if not admin:
        comments = comments.filter(Thread.department == u.department)
    return dict(
        user=u.name,
        admin=admin,
        demo=DEMO,
        connections=dict(
            writes=[
                k for k in ("publish", "reply", "moderate", "notify") if approved(k)
            ],
            meta=bool(env("META_APP_ID") and env("META_APP_SECRET")),
            google=bool(env("GOOGLE_CLIENT_ID") and env("GOOGLE_CLIENT_SECRET")),
            callback=BASE + "/oauth/callback" if BASE.startswith("https://") else "",
            googleCallback=env("GOOGLE_REDIRECT_URI") or BACKEND + "/oauth/callback",
            webhook=hook + "/webhooks/meta" if hook.startswith("https://") else "",
            whatsappWebhook=BASE + "/webhooks/whatsapp"
            if BASE.startswith("https://")
            else "",
        )
        if admin
        else {},
        provider=env("AI_PROVIDER", "gemini")
        if env("GEMINI_API_KEY") or env("AI_PROVIDER") == "ollama"
        else "Rules",
        channels=automation.status(db) if admin and not DEMO else [],
        settings=dict(
            **fields(
                db.get(Settings, 1),
                "enabled automation auto_comments auto_dms auto_hide fallback private retention",
            ),
            capture=CapturePolicy(**(db.get(Settings, 1).capture or {})).model_dump(),
        )
        if admin
        else {},
        accounts=[account(a) for a in rows(Account)] if admin else [],
        products=[fields(p, "name details") for p in db.query(Product)],
        departments=[
            dict(
                **fields(d, "name enabled description keywords fallback optin"),
                number=masked(d.phone) if admin else "",
                whatsappRoute=route_status(db, d) if admin and not DEMO and d.name in ("Sales", "Complaints") else "",
            )
            for d in db.query(Dept).order_by(Dept.id)
        ],
        threads=[
            thread(t)
            for t in (
                db.query(Thread)
                if admin
                else db.query(Thread).filter_by(department=u.department)
                if u.department
                else db.query(Thread).filter(False)
            )
            .order_by(Thread.updated.desc())
            .offset(offset)
            .limit(limit)
        ],
        leads=[lead(l) for l in rows(Lead)],
        comments=[
            comment(c)
            for c in comments.order_by(Comment.id.desc()).offset(offset).limit(limit)
        ],
        posts=[
            publication(p, records)
            for p, records in list(canonical(db))[offset : offset + limit]
        ]
        if admin
        else [],
        activity=[fields(a, "action detail platform") for a in rows(Audit)],
        notifications=[fields(n, "status error department") for n in rows(Notice)],
    )


def analytics(db, days=7):
    local = ZoneInfo("Asia/Kolkata")
    today = datetime.now(local).date()
    daily = {
        str(today - timedelta(days=i)): dict(
            date=str(today - timedelta(days=i)),
            Instagram=0,
            Facebook=0,
            YouTube=0,
            WhatsApp=0,
            Leads=0,
            Replies=0,
            Published=0,
            Comments=0,
        )
        for i in reversed(range(days))
    }

    def day(t):
        return daily.get(str(datetime.fromisoformat(t).astimezone(local).date()))

    metrics = Counter()
    departments = Counter()
    platforms = Counter()
    for sender, kind, created, p, status in (
        db.query(
            Message.sender,
            Message.kind,
            Message.created,
            Account.platform,
            Message.status,
        )
        .select_from(Message)
        .join(Thread, Thread.id == Message.thread)
        .join(Customer, Customer.id == Thread.customer)
        .join(Account, Account.id == Customer.account)
    ):
        bucket = day(created)
        if sender == "Customer":
            metrics["Comments" if kind == "Comment" else "Direct messages"] += 1
            if bucket:
                bucket[p] = bucket.get(p, 0) + 1
                platforms[p] += 1
                bucket["Comments"] += int(kind == "Comment")
        if sender == "AI" and status in ("Sent", "Delivery Verified", "Preview"):
            metrics["AI replies"] += 1
            if bucket:
                bucket["Replies"] += 1
    for l in db.query(Lead):
        metrics["Leads"] += 1
        if l.intent == "Sales":
            metrics["Sales leads"] += 1
        if l.intent == "Complaints":
            metrics["Complaints"] += 1
        if day(l.created):
            day(l.created)["Leads"] += 1
            departments[
                db.get(Dept, l.department).name if l.department else "Unassigned"
            ] += 1
    metrics["Pending"] = db.query(Thread).filter(Thread.pending != "").count()
    metrics["Moderated"] = (
        db.query(Comment)
        .filter(
            Comment.status.in_(
                [
                    "Hidden",
                    "Deleted",
                    "Approved",
                    "Rejected",
                    "Simulated Hide",
                    "Simulated Delete",
                ]
            )
        )
        .count()
    )
    metrics["Connected"] = (
        db.query(Account).filter_by(demo=DEMO, status="Connected").count()
    )
    metrics["WhatsApp accepted"] = (
        db.query(Notice)
        .filter(Notice.status.in_(["Accepted", "Delivered", "Read", "Sent"]))
        .count()
    )
    metrics["Failed"] = db.query(Notice).filter_by(status="Failed").count()
    metrics["Previews"] = db.query(Notice).filter_by(status="Preview").count()
    published = Counter()
    for p, records in canonical(db):
        if any((r.facebook_evidence or {}).get("published") is False for r in records):
            published["Unpublished"] += 1
            continue
        published[p.status] += 1
        if p.published and day(p.published):
            day(p.published)["Published"] += 1
    metrics["Published posts"] = published["Published"] + published["Simulated"]
    return dict(
        metrics=metrics,
        daily=list(daily.values()),
        platforms=platforms,
        departments=departments,
        publishing=published,
    )
