"""Optional, deterministic synthetic history. Never enqueue outbound jobs."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.core.config import DEMO, env, seal
from app.models import (
    Account,
    Audit,
    Comment,
    Complaint,
    Customer,
    Dept,
    Event,
    Lead,
    Message,
    Post,
    Publication,
    Session,
    Thread,
)
from app.services.notification import notification
from app.services.security import add, routes


def samples():
    if not DEMO or env("SAMPLE_DATA", "true").lower() != "true":
        return
    with Session.begin() as db:
        if db.query(Event).first() or db.query(Audit).first():
            return
        accounts = {a.platform: a for a in db.query(Account)}
        names = [
            "Ananya Rao",
            "Arjun Mehta",
            "Priya Singh",
            "Rohan Kapoor",
            "Mira Patel",
            "Dev Shah",
            "Kavya Joshi",
            "Aarav Nair",
            "Isha Verma",
            "Riya Desai",
            "Kabir Das",
            "Neha Roy",
        ]
        queries = [
            "How can I buy this?",
            "My order arrived damaged",
            "Where is my delivery?",
            "Interested in a collaboration",
            "Do you offer bulk orders?",
            "Can someone help me?",
        ]
        plans = [
            [18, 9, 5],
            [32, 17, 9],
            [25, 13, 6],
            [43, 24, 13],
            [34, 18, 9],
            [51, 30, 16],
            [42, 24, 12],
        ]
        start = datetime.now(ZoneInfo("Asia/Kolkata"))
        for day, counts in enumerate(plans):
            for i in range(sum(counts)):
                stamp = (
                    (
                        start
                        - timedelta(
                            days=6 - day,
                            minutes=(sum(counts) - i)
                            * min(4, (start.hour * 60 + start.minute) / 110),
                        )
                    )
                    .astimezone(timezone.utc)
                    .isoformat()
                )
                p = ["Instagram", "Facebook", "YouTube"][
                    0 if i < counts[0] else 1 if i < sum(counts[:2]) else 2
                ]
                a = accounts[p]
                uid = f"sample-{day}-{i}"
                dep = [1, 1, 3, 1, 2, 4, 5, 6, 1, 3][i % 10]
                product = i % 3 + 1
                islead = i < [5, 9, 6, 12, 8, 16, 11][day]
                kind = "DM" if p != "YouTube" and i % 3 == 0 else "Comment"
                body = (
                    queries[dep - 1]
                    if islead or i % 7 == 0
                    else "Love this collection!"
                )
                c = add(
                    db,
                    Customer(
                        account=a.id,
                        name=names[(day + i) % 12],
                        language="English",
                        external=uid,
                        created=stamp,
                        phone=seal("+12025550123") if islead else "",
                        consent="yes" if islead else "unknown",
                    ),
                )
                t = add(
                    db,
                    Thread(
                        customer=c.id,
                        product=product,
                        department=dep,
                        last=body,
                        created=stamp,
                        updated=stamp,
                        status="Open" if islead or i % 7 == 0 else "Closed",
                        pending=list(routes)[dep - 1]
                        if not islead and i % 7 == 0
                        else "",
                    ),
                )
                e = add(db, Event(account=a.id, external=uid, created=stamp))
                m = add(
                    db,
                    Message(
                        event=e.id,
                        thread=t.id,
                        kind=kind,
                        sender="Customer",
                        body=seal(body),
                        created=stamp,
                        intent=list(routes)[dep - 1] if islead else "Feedback",
                        language="English",
                    ),
                )
                if kind == "Comment":
                    db.add(
                        Comment(
                            message=m.id,
                            product=product,
                            category="General inquiry"
                            if "?" in body
                            else "Positive feedback",
                            confidence="0.91",
                            action="allow",
                            created=stamp,
                        )
                    )
                if i % 5:
                    db.add(
                        Message(
                            thread=t.id,
                            event=e.id,
                            kind=kind,
                            sender="AI",
                            body=seal("Thank you!"),
                            created=stamp,
                            status="Preview",
                        )
                    )
                if islead:
                    l = add(
                        db,
                        Lead(
                            thread=t.id,
                            event=e.id,
                            product=product,
                            department=dep,
                            intent=list(routes)[dep - 1],
                            query=body,
                            created=stamp,
                        ),
                    )
                    if dep == 2:
                        db.add(Complaint(lead=l.id))
                    n = notification(db, db.get(Dept, dep), l)
                    n.created = stamp
                    db.flush()
                    db.query(Audit).order_by(Audit.id.desc()).first().created = stamp
                if (
                    i
                    in (
                        [1, counts[0] + 1, sum(counts[:2]) + 1, 2, 3][
                            : [2, 4, 2, 3, 2, 5, 3][day]
                        ]
                    )
                ):
                    post = add(
                        db,
                        Post(
                            caption=[
                                "Meet the new Studio collection",
                                "Sound for every moment",
                                "Behind the scenes",
                            ][product - 1],
                            product=product,
                            request=uid,
                            created=stamp,
                        ),
                    )
                    db.add(
                        Publication(
                            account=a.id,
                            post=post.id,
                            status="Simulated",
                            external=uid,
                            created=stamp,
                            published=stamp,
                            due=stamp,
                        )
                    )
            db.add(
                Audit(
                    action="Post published · simulated",
                    detail="Studio collection",
                    platform="YouTube",
                    created=stamp,
                )
            )
            db.add(
                Audit(
                    action="New sales lead",
                    detail=names[day] + " · Wireless Headphones",
                    platform="Facebook",
                    created=stamp,
                )
            )
            db.add(
                Audit(
                    action="AI replied to a comment",
                    detail=names[day + 1] + " · Studio Speaker",
                    platform="Instagram",
                    created=stamp,
                )
            )
