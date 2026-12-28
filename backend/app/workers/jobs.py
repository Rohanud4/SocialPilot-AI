import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import update
from sqlalchemy.exc import OperationalError

from app.agents.workflow import process
from app.core.config import DEMO, approved, env, reveal
from app.integrations import social as api
from app.integrations.sync import youtube
from app.models import (
    Account,
    Audit,
    Comment,
    CommentCase,
    Customer,
    Delivery,
    Dept,
    Event,
    Job,
    Lead,
    Media,
    Message,
    Notice,
    Post,
    Processed,
    Publication,
    Review,
    Session,
    Settings,
    Thread,
    now,
    queue,
)
from app.schemas import Incoming
from app.services import automation
from app.webhooks.meta import ingest
from app.workers import youtube_pacing as pacing


def log_reply(db, job, msg):
    event = db.get(Event, msg.event) if msg.event else None
    if event and db.get(Account, event.account).platform == "YouTube":
        logging.getLogger("uvicorn.error").info(
            "YouTube delivery at=%s event=%s message=%s stage=%s attempt=%d job=%s status=%s receipt=%s",
            now(),
            msg.event,
            msg.id,
            job.kind,
            job.attempts,
            job.state,
            msg.status,
            bool(msg.external),
        )


def finish(db, j, persist=False):
    if j.kind == "wa_reply":
        from app.services.whatsapp import dispatch

        return dispatch(db, j)
    if j.kind == "ingest":
        delivery = db.get(Delivery, j.target)
        try:
            with db.begin_nested():
                ingest(db, json.loads(reveal(delivery.payload)), delivery.id)
                delivery.payload = ""
            j.state = "Done"
            j.error = ""
        except Exception as exc:
            j.error = type(exc).__name__ + " processing webhook"
            j.state = "Queued" if j.attempts < 5 else "Failed"
            j.due = api.later(10 * 2**j.attempts)
        db.add(Audit(action="Inbound webhook · " + j.state, detail=j.error))
        return
    if j.kind == "verify_reply":
        msg = db.get(Message, j.target)
        try:
            if not msg.external or msg.status != "Sent":
                raise api.ProviderError("Missing accepted reply")
            evidence = api.verify_reply(db, msg)
        except (api.ProviderError, api.Wait, api.Unknown, ValueError, KeyError) as exc:
            j.error = (
                str(exc)
                if isinstance(exc, (api.ProviderError, api.Wait, api.Unknown))
                else "Incomplete readback"
            )
            j.state = "Queued" if j.attempts < 6 else "Failed"
            j.due = api.later(
                max(getattr(exc, "retry_after", 0), min(300, 5 * 2**j.attempts))
            )
            msg.error = (
                "Accepted. Verification pending."
                if j.state == "Queued"
                else "Accepted. Readback failed. Do not resend."
            )
            if j.state == "Failed":
                if (
                    msg.kind == "Comment"
                    and db.get(
                        Account,
                        db.get(Customer, db.get(Thread, msg.thread).customer).account,
                    ).platform
                    == "Facebook"
                ):
                    msg.error = "Accepted. " + j.error + " Do not resend."
                automation.outcome(db, msg, False, "Verification failed")
        else:
            j.state = "Done"
            j.error = msg.error = ""
            if evidence:
                from app.integrations.facebook_public import record

                record(msg, evidence)
                automation.outcome(db, msg, True, "Page reply confirmed")
            else:
                msg.status = "Delivery Verified"
                automation.outcome(db, msg, True, "Delivery verified")

        log_reply(db, j, msg)
        db.add(
            Audit(
                action="Reply verification · " + j.state,
                detail=f"Message {msg.id} · {j.error}",
            )
        )
        return
    obj = db.get(
        {
            "notify": Notice,
            "publish": Publication,
            "reply": Message,
            "moderate": Review,
        }[j.kind],
        j.target,
    )
    if j.kind == "notify" and not DEMO and not obj.lead:
        if obj.external or obj.created < env("WHATSAPP_FORWARD_FROM", "9999"):
            j.state, j.error = "Review", "Existing notification excluded from replay"
            return
    if j.kind == "notify" and obj.lead and not DEMO and obj.status != "Preview":
        from app.services.notification import blockers

        if obj.external:
            j.state = "Done"
            return
        lead = db.get(Lead, obj.lead)
        customer = db.get(Customer, db.get(Thread, lead.thread).customer)
        reason = blockers(db, db.get(Dept, obj.department), lead)
        if (
            customer.consent != "yes"
            or not customer.phone
            or lead.department != obj.department
        ):
            reason = "Consent revoked or assignment changed"
            j.state = obj.status = "Failed"
        elif reason:
            j.state = obj.status = "Pending"
        if reason:
            j.error = obj.error = reason
            return
    review = obj if j.kind == "moderate" else None
    if j.kind == "moderate":
        obj = db.get(Comment, obj.comment)
    case = None
    if review and not review.authorized:
        case = db.query(CommentCase).filter_by(comment=obj.id).first()
    elif j.kind == "reply" and obj.sender == "AI" and obj.kind == "Private reply":
        case = db.query(CommentCase).filter_by(private_message=obj.id).first()
    retries = 9
    instagram = False
    try:
        if case:
            from app.services.comment_intake import Policy

            policy = Policy(**(db.get(Settings, 1).comment_policy or {}))
            retries = policy.retries
            source = db.get(Message, db.get(Comment, case.comment).message)
            customer = db.get(Customer, db.get(Thread, case.thread).customer)
            callback = bool(not review and (source.decision or {}).get("callbackAck"))
            if not review and case.context.get("trialSince"):
                from app.services.engagement import feedback_removal

                if (
                    not policy.feedbackTrial
                    or case.context["trialSince"] != policy.deleteSince
                    or not feedback_removal(
                        db.get(Settings, 1),
                        db.get(Account, customer.account).platform,
                        db.get(Comment, case.comment),
                        source,
                    )
                ):
                    raise api.ProviderError(
                        "Disposable comment trial expired or disabled."
                    )
            if (
                not policy.enabled
                or (policy.manual and not callback and case.kind != "Complaint")
                or db.get(Thread, case.thread).owner != "AI"
            ):
                raise api.ProviderError("Comment automation paused")
            if review:
                if (
                    not policy.hide
                    or not db.get(Settings, 1).automation
                    or not db.get(Settings, 1).enabled
                    or db.get(Account, customer.account).platform
                    not in ("Instagram", "Facebook")
                    or (source.decision or {}).get("complaintReview")
                    or source.intent == "Complaints"
                    or (source.decision or {}).get("sentiment") == "negative"
                    and obj.category not in ("Spam", "Scam")
                    or review.action != "Hide"
                    or obj.category not in policy.categories
                    or float(obj.confidence or 0) < policy.threshold
                    or obj.visibility != "Visible"
                    or case.kind == "Complaint"
                ):
                    raise api.ProviderError("Hide requires manual approval")
            elif callback:
                if (
                    not policy.callbackDM
                    or customer.consent != "yes"
                    or case.consent != "yes"
                    or not case.lead
                ):
                    raise api.ProviderError(
                        "Private callback paused or consent unavailable"
                    )
            elif not (
                policy.apology
                if case.kind == "Complaint"
                else policy.consentDM and customer.consent != "no"
            ):
                raise api.ProviderError("Private follow-up paused")
            previous = (
                db.query(Job)
                .join(
                    Review if review else Message,
                    Job.target == (Review.id if review else Message.id),
                )
                .join(
                    CommentCase,
                    CommentCase.comment == Review.comment
                    if review
                    else CommentCase.private_message == Message.id,
                )
                .join(Thread, Thread.id == CommentCase.thread)
                .join(Customer, Customer.id == Thread.customer)
                .filter(
                    Job.kind == j.kind,
                    Job.state.in_(["Failed", "Review"]),
                    Job.error != "Comment automation paused after provider failures. Check permissions.",
                    Job.error != "Stopped before provider submission. No automatic replay.",
                    Job.updated >= api.later(-3600),
                    Customer.account == customer.account,
                    Job.id != j.id,
                )
                .order_by(Job.updated.desc())
                .limit(3)
                .all()
            )
            if len(previous) >= 3 or any(
                any(
                    k in (failed.error or "").lower()
                    for k in (
                        "permission",
                        "restricted",
                        "expired",
                        "190",
                        "provider 10",
                        "provider 200",
                        "eligible",
                        "blocked",
                    )
                )
                for failed in previous
            ):
                raise api.ProviderError(
                    "Comment automation paused after provider failures. Check permissions."
                )
        manual = (
            review
            and review.authorized
            and review.action in ("Hide", "Restore")
            and env("ALLOW_MANUAL_MODERATION", "false").lower() == "true"
        )
        if review and not review.authorized and not DEMO and not case:
            raise api.ProviderError(
                "Automatic hiding requires a configured comment case."
            )
        if review and not review.authorized and not db.get(Settings, 1).auto_hide:
            raise api.ProviderError("Automatic moderation paused")
        if not DEMO and not manual and not approved(j.kind):
            raise api.ProviderError(
                "Action locked. Explicit approval required before enabling live writes."
            )
        if j.kind == "publish":
            if not DEMO and not obj.authorized_at:
                raise api.ProviderError("Unapproved publication. Submit a new post.")
            if obj.published or obj.status == "Cancelled":
                j.state = "Done"
                return
            if DEMO:
                obj.external = api.publish(db, obj)
            else:
                from fastapi import HTTPException

                from app.routes.api import check_publish_access

                account = db.get(Account, obj.account)
                instagram = account.platform == "Instagram"
                post = db.get(Post, obj.post)
                video = post.media and db.get(Media, post.media).kind == "video"

                # SQLite WAL cannot promote an old read snapshot after another
                # worker commits. Release it before validation or provider I/O.
                api.release_snapshot(db)

                def checkpoint(status):
                    obj.status = status
                    obj.error = ""
                    if persist:
                        db.commit()

                try:
                    check_publish_access(account)
                except HTTPException as exc:
                    raise api.ProviderError(exc.detail)
                checkpoint(
                    "Processing"
                    if obj.external or (instagram and obj.container)
                    else "Uploading"
                )
                api.token(account)
                key = api.publish(db, obj, checkpoint)
                if not isinstance(key, str) or not key.strip():
                    raise api.Unknown("Missing provider ID. Verify provider outcome.")
                obj.external = key
                obj.upload_session = ""
                checkpoint("Processing" if video else "Publishing")
                if video:
                    obj.url = api.confirm_video(account, obj, post)
                elif account.platform == "Facebook":
                    from app.services.facebook_publications import evidence

                    item = api.graph(
                        account,
                        key,
                        params={
                            "fields": "id,is_published,permalink_url,privacy,targeting,feed_targeting"
                        },
                    )
                    obj.facebook_evidence = evidence(item)
                    if (
                        str(item.get("id")) != key
                        or item.get("is_published") is not True
                    ):
                        raise api.Wait(
                            "Facebook accepted the post. Publication has not been confirmed."
                        )
                    obj.url = item.get("permalink_url", "")
                else:
                    try:
                        obj.url = api.publication_url(account, key)
                    except Exception:
                        db.add(
                            Audit(
                                action="Permalink unavailable",
                                detail="Sync Posts to refresh the URL",
                            )
                        )
            obj.published = now()
            obj.status = "Simulated" if DEMO else "Published"
            obj.error = ""
        elif j.kind == "moderate":
            obj.status = api.moderate(db, review, obj)
            if not DEMO:
                obj.visibility = obj.status
        elif DEMO:
            raise api.ProviderError("Live delivery disabled")
        elif j.kind == "notify":
            obj.external = api.notify(db, obj)
            obj.status = "Accepted"
            obj.error = ""
            if persist and not DEMO:
                from app.webhooks.meta import reconcile_notice

                db.flush()
                reconcile_notice(db, obj)
                if obj.status == "Failed":
                    return
        else:
            if (
                not obj.reply_key
                or obj.external
                or obj.status not in ("Queued", "AI Generated")
            ):
                raise api.ProviderError("Missing reply approval or already processed")
            if (
                case
                and persist
                and db.get_bind().dialect.name == "sqlite"
            ):
                # Release the read transaction before claiming the private write.
                # A concurrent webhook can otherwise make the WAL snapshot stale.
                db.commit()
                claimed = db.execute(
                    update(Message)
                    .where(
                        Message.id == j.target,
                        Message.status == "Queued",
                        Message.external == "",
                        Message.reply_key.is_not(None),
                    )
                    .values(status="Sending")
                )
                if claimed.rowcount != 1:
                    raise api.Unknown("Private reply was already claimed")
            obj.status = "Sending"
            if persist:
                db.commit()
                db.expire_all()
            receipt = api.reply(db, obj)
            if not isinstance(receipt, str) or not receipt.strip():
                raise api.Unknown("Missing reply ID")
            # A concurrent webhook may have committed during provider I/O.
            # Drop any read snapshot and write the receipt before loading
            # expired job attributes. Never repeat the provider POST.
            if persist and db.get_bind().dialect.name == "sqlite":
                api.release_snapshot(db)
            obj.external = receipt
            obj.source_time = now()
            obj.error = ""
            obj.status = "Sent"
            if persist:
                db.flush()
            if obj.sender == "AI":
                queue(db, "verify_reply", obj.id, due=api.later(3))
        j.state = "Done"
        j.error = ""
    except api.Wait as exc:
        j.error = str(exc)
        if j.kind == "publish":
            obj.status = "Processing" if obj.external or obj.container else "Uploading"
            obj.error = j.error
        if j.kind == "notify" and not DEMO:
            obj.status = "Pending"
            obj.error = j.error
            if j.error.startswith("WhatsApp preflight blocked"):
                j.state = "Pending"
                return
        if instagram:
            if j.attempts >= api.IG_MAX_CHECKS:
                j.state = "Failed"
                j.error = "Instagram timed out after repeated checks. " + j.error
            else:
                j.state = "Queued"
                j.due = api.later(30)
        elif j.attempts < (40 if j.kind == "publish" else retries + 1):
            j.state = "Queued"
            j.due = api.later(
                min(60, 3 * 2 ** min(j.attempts, 5))
                if j.kind == "publish"
                else max(getattr(exc, "retry_after", 0), min(300, 5 * 2**j.attempts))
            )
        else:
            j.state = "Failed"
    except api.Unknown:
        if j.kind == "publish" and obj.external:
            j.state = (
                "Queued"
                if j.attempts < (api.IG_MAX_CHECKS if instagram else 40)
                else "Failed"
            )
            j.due = api.later(30)
            j.error = obj.error = (
                "Provider status unavailable. Checking the existing video."
            )
        else:
            j.state = "Review"
            j.error = "Provider outcome uncertain. Check the provider before submitting again."
            if instagram and obj.container and obj.status == "Processing":
                j.error = "Instagram container status uncertain or already published. Check Instagram before submitting again."
    except api.YouTubeSourceUnavailable as exc:
        if j.kind != "reply":
            raise
        j.state = obj.status = "Failed"
        j.error = obj.error = str(exc)
        obj.reply_key = None
        log_reply(db, j, obj)
        db.add(
            Audit(
                action="Source unavailable",
                platform="YouTube",
                detail=f"Reply #{obj.id} skipped. No provider write.",
            )
        )
        return
    except api.ProviderError as exc:
        j.error = str(exc)
        j.state = "Failed"
    except Exception as exc:
        j.error = type(exc).__name__ + " · confirm provider outcome"
        j.state = "Review"
    if j.state in ["Failed", "Review"]:
        obj.status = j.state
        obj.error = j.error
    if review:
        source_msg = db.get(Message, obj.message)
        deletion_receipt = (
            review.result
            if review.action == "Delete"
            and (review.result or "").startswith("DELETE HTTP")
            else ""
        )
        review.result = j.error or (
            f"Meta success · {obj.status} confirmed by readback"
            if not DEMO
            and db.get(
                Account,
                db.get(Customer, db.get(Thread, source_msg.thread).customer).account,
            ).platform
            in ("Facebook", "Instagram")
            else obj.status
        )
        if review.action == "Delete" and review.created:
            from datetime import datetime

            elapsed = (
                datetime.fromisoformat(now()) - datetime.fromisoformat(review.created)
            ).total_seconds()
            timing = [f"{elapsed:.2f}s from queue"]
            if source_msg.source_time:
                event_elapsed = (
                    datetime.fromisoformat(now())
                    - datetime.fromisoformat(source_msg.source_time)
                ).total_seconds()
                timing.append(f"{event_elapsed:.2f}s from comment")
            review.result = " · ".join(
                filter(None, [deletion_receipt, review.result, *timing])
            )
        if review.action == "Delete" and j.state == "Review":
            source_msg.decision = {
                **(source_msg.decision or {}),
                "deleteUnconfirmed": True,
            }
        db.add(
            Audit(
                action="Moderation result",
                detail=f"Comment #{obj.id} · {obj.category} · {review.action} · {review.result}"[
                    :300
                ],
            )
        )
    if case:
        db.add(
            Audit(
                platform=db.get(Account, db.get(Event, source.event).account).platform,
                action="Comment hide" if review else "Private reply",
                detail=f"Case #{case.id} · {j.state} · {obj.status} · {j.error or ''}"[
                    :300
                ],
                department=case.department,
            )
        )
    if j.kind == "reply":
        log_reply(db, j, obj)
        if j.state in ("Failed", "Review"):
            automation.outcome(db, obj, False, j.state)
        if j.state == "Failed":
            obj.reply_key = None
        if j.state == "Queued":
            obj.status = "Queued"
            obj.error = j.error
    db.add(
        Audit(
            action=j.kind + " · " + j.state,
            detail=f"#{j.target} · {j.error or obj.status}",
        )
    )


def run_job(job_id):
    with Session.begin() as db:
        if not db.execute(
            update(Job)
            .where(
                Job.id == job_id,
                Job.state == "Queued",
                Job.demo == DEMO,
                Job.due <= now(),
            )
            .values(state="Running", attempts=Job.attempts + 1)
        ).rowcount:
            return
    try:
        with Session() as db:
            job = db.get(Job, job_id)
            db.info["dispatch"] = True
            finish(db, job, persist=True)
            db.commit()
    except Exception as exc:
        logging.getLogger("uvicorn.error").error(
            "Dispatch interrupted job=%s error=%s", job_id, type(exc).__name__
        )
        for attempt in range(3):
            try:
                with Session.begin() as db:
                    job = db.get(Job, job_id)
                    if job.state == "Running":
                        recover(db, job)
                return
            except OperationalError:
                time.sleep(0.25 * (attempt + 1))


def recover(db, job):
    if job.kind == "wa_reply":
        msg = db.query(Message).filter_by(reply_key=job.key).first()
        if not msg:
            job.state = "Queued" if job.attempts < 3 else "Review"
            return
        if msg.status == "Sending":
            msg.status = "Review"
            msg.error = "Submission interrupted. Check Meta before retrying."
    if job.kind in ("ingest", "verify_reply"):
        job.state = "Queued"
        return
    if job.kind == "publish":
        pub = db.get(Publication, job.target)
        if (
            pub
            and pub.authorized_at
            and not pub.published
            and (
                pub.external
                or (
                    pub.upload_session
                    and db.get(Account, pub.account).platform == "YouTube"
                )
            )
        ):
            job.state = "Queued"
            job.due = api.later(10)
            return
        if pub:
            pub.status = "Review"
            pub.error = "Interrupted. Check the platform before submitting again."
    if job.kind == "notify":
        notice = db.get(Notice, job.target)
        notice.status = "Review"
        notice.error = "WhatsApp submission interrupted. Reconcile before retry."
    if job.kind == "reply":
        message = db.get(Message, job.target)
        if message.kind == "Private reply" and message.external:
            if message.status not in ("Delivery Verified", "Read", "Delivered"):
                message.status = "Sent"
                if (
                    not db.query(Job)
                    .filter_by(key=f"verify_reply:{message.id}")
                    .first()
                ):
                    queue(db, "verify_reply", message.id)
            job.state = "Done"
            return
        if (
            message.kind == "Private reply"
            and message.status == "Queued"
        ):
            # Sending is durably committed before the provider request.
            message.decision = {
                **(message.decision or {}),
                "stoppedBeforeDispatch": True,
            }
            message.status = job.state = "Review"
            message.error = job.error = (
                "Stopped before provider submission. No automatic replay."
            )
            return
        message.status = "Review"
        automation.outcome(db, message, False, "Review")
        message.error = "Interrupted. Verify delivery on the platform."
    if job.kind == "moderate":
        review = db.get(Review, job.target)
        review.result = "Interrupted. Verify on platform."
        comment = db.get(Comment, review.comment)
        comment.status = "Review"
        if review.action == "Delete":
            source = db.get(Message, comment.message)
            source.decision = {**(source.decision or {}), "deleteUnconfirmed": True}
    job.state = "Review"


def moderate_verified_violations():
    """Separate moderation transaction. Never affect private message delivery."""
    from app.services.engagement import SUBMITTED_PRIVATE_REPLY, queue_violation_delete

    if not approved("moderate"):
        return
    with Session.begin() as db:
        cfg = db.get(Settings, 1)
        if not (cfg.comment_policy or {}).get("deleteViolations"):
            return
        for dm in (
            db.query(Message)
            .join(CommentCase, CommentCase.private_message == Message.id)
            .filter(
                Message.kind == "Private reply",
                Message.status.in_(SUBMITTED_PRIVATE_REPLY),
                Message.source_time >= api.later(-60),
                Message.external != "",
            )
        ):
            queue_violation_delete(db, dm)


def recover_private():
    # A claimed job can outlive a crashed worker. Never repeat an uncertain POST.
    with Session.begin() as db:
        stale = (
            db.query(Job)
            .join(Message, Message.id == Job.target)
            .filter(
                Job.kind == "reply",
                Job.demo == DEMO,
                Job.state == "Running",
                Job.updated < api.later(-600),
                Message.kind == "Private reply",
            )
            .with_for_update()
            .all()
        )
        for job in stale:
            recover(db, job)
            db.add(
                Audit(
                    action="Private reply interrupted",
                    detail=f"Job #{job.id} · manual verification required",
                )
            )


def tick(pool=None, slots=None):
    with Session() as db:
        rows = (
            db.query(Job.id, Job.kind)
            .filter_by(state="Queued", demo=DEMO)
            .filter(Job.kind.in_(("ingest","publish","reply","verify_reply","notify","moderate","wa_reply")))
            .filter(Job.due <= now())
            .order_by(Job.due)
            .limit(32)
            .all()
        )
    for job_id, kind in rows:
        if pool and kind in ("publish", "reply", "verify_reply", "notify", "wa_reply"):
            if slots.acquire(blocking=False):
                pool.submit(run_job, job_id).add_done_callback(
                    lambda _: slots.release()
                )
        else:
            run_job(job_id)


def pending_notices():
    if DEMO or not approved("notify"):
        return
    from app.services.notification import blockers

    with Session.begin() as db:
        for j in db.query(Job).filter_by(kind="notify", state="Pending", demo=False):
            n = db.get(Notice, j.target)
            if n.external or not n.lead:
                continue
            reason = blockers(db, db.get(Dept, n.department), db.get(Lead, n.lead))
            n.error = j.error = reason
            if not reason:
                n.status = j.state = "Queued"
                j.due = now()


def poll_if_due():
    if DEMO:
        return
    from app.models import ReplyChannel

    due = []
    with Session() as db:
        accounts = (
            db.query(Account)
            .filter_by(platform="YouTube", demo=False, status="Connected")
            .all()
        )
        for a in accounts:
            row = db.query(ReplyChannel).filter_by(account=a.id, kind="Comment").first()
            trial = bool(
                row
                and row.test_text
                and row.deadline
                and row.deadline > now()
                and row.since >= api.later(-900)
            )
            live = bool(
                row and (row.enabled or row.test_text == automation.FIRST_ELIGIBLE)
            )
            state = pacing.states.setdefault(a.id, pacing.Pace())
            state.interval = state.delay(len(accounts), live, trial)
            if time.monotonic() < state.retry_at:
                continue
            if (
                state.failures
                or not a.poll_cursor
                or a.poll_cursor <= api.later(-state.interval + 0.1)
            ):
                due.append(a.id)
    if due:
        poll(due)


def poll(ids=None):
    if DEMO:
        return
    if ids is None:
        with Session() as db:
            ids = [
                a.id
                for a in db.query(Account).filter_by(
                    demo=False, platform="YouTube", status="Connected"
                )
            ]
    for id in ids:
        with Session() as db:
            a = db.get(Account, id)
            if not a or a.status != "Connected" or a.demo or a.platform != "YouTube":
                continue
            state = pacing.states.setdefault(id, pacing.Pace())
            cutoff = a.poll_cursor or a.created
            from datetime import datetime, timedelta

            cutoff = (datetime.fromisoformat(cutoff) - timedelta(minutes=5)).isoformat()
            start = now()
            try:
                # Do not hold a SQLite read transaction across token refresh.
                # Only persist refreshed credentials if this connection is unchanged.
                previous_token = a.token
                db.expunge(a)
                db.commit()
                a._poll_pages = 0
                items = list(youtube(a))
                activity = False
                if a.token != previous_token:
                    if not db.execute(
                        update(Account)
                        .where(
                            Account.id == id,
                            Account.status == "Connected",
                            Account.token == previous_token,
                            Account.external == a.external,
                        )
                        .values(
                            token=a.token,
                            refresh=a.refresh,
                            expires=a.expires,
                            permissions=a.permissions,
                        )
                    ).rowcount:
                        continue
                    db.commit()
                from app.integrations.sync import (
                    archive,
                    reconcile_youtube,
                    youtube_metadata,
                )

                own = {v.external for v in db.query(Account).filter_by(demo=False)}
                items.sort(
                    key=lambda v: (v["time"], v["event"] != v.get("youtubeRoot"))
                )
                # Drop the pre-network SQLite snapshot before competing with webhook writes.
                db.commit()
                if not db.execute(
                    update(Account)
                    .where(
                        Account.id == id,
                        Account.status == "Connected",
                        Account.poll_cursor == a.poll_cursor,
                        Account.external == a.external,
                    )
                    .values(synced=start, poll_cursor=start, error="")
                ).rowcount:
                    continue
                current = db.get(Account, id)
                reconcile_youtube(db, current, items, start)
                for item in items:
                    if item["customer"] in own or not item["text"]:
                        continue
                    if (
                        not item["customer"]
                        or not item.get("canReply", True)
                        or (item["time"] < cutoff and item["time"] < api.later(-3600))
                        or db.query(Event.id)
                        .filter_by(account=id, external=item["event"])
                        .first()
                    ):
                        archive(db, current, item)
                        continue
                    meta = youtube_metadata(item)
                    e = Incoming(
                        platform="YouTube",
                        **{k: v for k, v in item.items() if k not in meta},
                    )
                    logging.getLogger("uvicorn.error").info(
                        "YouTube detected at=%s published=%s type=%s",
                        now(),
                        e.time,
                        "root"
                        if e.event == meta.get("youtubeRoot", e.event)
                        else "followup",
                    )
                    process(db, current, e, youtube_meta=meta)
                    activity = True
                db.commit()
                state.success(start, a._poll_pages, activity)
                from app.services.security import public_number

                logging.getLogger("uvicorn.error").info(
                    "YouTube public sync completed at=%s customer_items=%d followups=%d possible_phone_items=%d",
                    start,
                    len(items),
                    sum(v["event"] != v.get("youtubeRoot", v["event"]) for v in items),
                    sum(public_number(v.get("text", "")) for v in items),
                )
            except (
                api.ProviderError,
                api.Wait,
                api.Unknown,
                ValueError,
                KeyError,
            ) as exc:
                db.rollback()
                error = (
                    str(exc)
                    if isinstance(exc, (api.ProviderError, api.Wait, api.Unknown))
                    else "Invalid YouTube comment response"
                )
                db.execute(update(Account).where(Account.id == id).values(error=error))
                delay = state.failed(exc)
                logging.getLogger("uvicorn.error").warning(
                    "YouTube poll failed type=%s retry_seconds=%s",
                    type(exc).__name__,
                    delay,
                )
                db.add(
                    Audit(
                        action="YouTube polling error", platform="YouTube", detail=error
                    )
                )
                db.commit()


def active_instagram(db, account, kind):
    if DEMO or not approved("reply") or account.platform != "Instagram":
        return None
    cfg = db.get(Settings, 1)
    r = automation.channel(db, account, kind)
    if (
        not cfg
        or not cfg.automation
        or not cfg.enabled
        or not r
        or account.demo
        or account.status != "Connected"
    ):
        return None
    if (r.enabled and r.verified) or (
        r.test_text == automation.FIRST_ELIGIBLE and not r.test_event
    ):
        return r.since
    return None


def instagram_incoming(account, kind, cutoff):
    from app.integrations.sync import timestamp

    public = kind == "Comment"
    if public:
        path = account.external + "/media"
        params = dict(
            fields="id,comments.limit(25){id,from,text,timestamp,hidden,replies.limit(25){id,from,text,timestamp,hidden}}",
            limit=10,
        )
    else:
        path = (account.page_id or account.external) + "/conversations"
        params = dict(
            platform="instagram",
            fields="id,updated_time,messages.limit(10){id,from,to,message,created_time}",
            limit=10,
        )
    result = api.graph(account, path, params=params)
    for group in result["data"]:
        items = group.get("comments" if public else "messages", {}).get("data", [])
        if public:
            items = [
                item
                for root in items
                for item in [root, *root.get("replies", {}).get("data", [])]
            ]
        for item in items:
            sender = item.get("from") or {}
            uid = sender.get("id")
            raw = item.get("timestamp" if public else "created_time")
            text = item.get("text" if public else "message")
            if (
                not raw
                or not uid
                or uid in (account.external, account.page_id)
                or not item.get("id")
                or not text
                or not text.strip()
                or item.get("hidden")
            ):
                continue
            when = timestamp(raw)
            if when < cutoff or when > now():
                continue
            if not public and [
                x.get("id") for x in item.get("to", {}).get("data", [])
            ] != [account.external]:
                continue
            yield Incoming(
                platform="Instagram",
                kind=kind,
                event=item["id"],
                customer=uid,
                name=sender.get("username") or sender.get("name") or "",
                text=text,
                time=when,
                post=group["id"] if public else "",
            )


def poll_instagram():
    """Read live Graph edges independently of webhook availability. Same durable event key as webhooks."""
    if DEMO:
        return
    from sqlalchemy.exc import SQLAlchemyError

    with Session() as db:
        accounts = (
            db.query(Account)
            .filter_by(platform="Instagram", status="Connected", demo=False)
            .all()
        )
        targets = [
            (a, kind, since)
            for a in accounts
            for kind in ("Comment",)
            if (since := active_instagram(db, a, kind))
        ]
    for account, kind, since in targets:
        try:
            items = sorted(
                instagram_incoming(account, kind, max(since, api.later(-3600))),
                key=lambda e: e.time,
            )
            for item in items:
                with Session.begin() as db:
                    a = db.get(Account, account.id)
                    if (
                        a.external != account.external
                        or active_instagram(db, a, kind) != since
                    ):
                        break
                    if (
                        db.query(Account)
                        .filter_by(external=item.customer, demo=False)
                        .first()
                    ):
                        continue
                    if not process(db, a, item).get("duplicate"):
                        db.add(
                            Audit(
                                platform="Instagram",
                                action="Instagram Graph sync",
                                detail=kind + " received",
                            )
                        )
            with Session.begin() as db:
                db.execute(
                    update(Account).where(Account.id == account.id).values(synced=now())
                )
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
                        platform="Instagram",
                        action="Instagram Graph sync failed",
                        detail=kind + " · " + type(exc).__name__,
                    )
                )


def poll_meta():
    """Read-only backfill if Meta delivery is late. Never trigger AI on imports."""
    if DEMO:
        return
    from sqlalchemy.exc import SQLAlchemyError

    from app.integrations.sync import archive, comments
    from app.integrations.sync import posts as sync_posts

    with Session() as db:
        ids = [
            a.id
            for a in db.query(Account).filter(
                Account.demo.is_(False),
                Account.status == "Connected",
                Account.platform.in_(["Facebook", "Instagram"]),
            )
        ]
    for aid in ids:
        try:
            with Session() as db:
                a = db.get(Account, aid)
                if a.platform == "Facebook":
                    sync_posts(db, a)
                    db.commit()
                posts = [
                    p.external
                    for p in db.query(Publication)
                    .filter_by(account=aid, status="Published")
                    .order_by(Publication.published.desc())
                    .limit(10)
                ]
                events = [v for post in posts for v in comments(a, post)]
            with Session.begin() as db:
                a = db.get(Account, aid)
                if a.status == "Connected":
                    since = active_instagram(db, a, "Comment")
                    for item in events:
                        if a.platform == "Facebook":
                            from app.services.facebook_live import receive

                            if receive(db, a, item, "Comment"):
                                continue
                        # Give fresh Graph comments to the live path before read-only import.
                        if (
                            since
                            and item["time"] >= max(since, api.later(-3600))
                            and item.get("customer")
                            and not item.get("hidden")
                        ):
                            if (
                                not db.query(Event)
                                .filter_by(account=a.id, external=item["event"])
                                .first()
                            ):
                                continue
                        archive(db, a, item)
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
                        action="Meta comment sync",
                        detail=f"Account {aid} · {type(exc).__name__}",
                    )
                )


def expire():
    with Session.begin() as db:
        cutoff = api.later(-86400 * db.get(Settings, 1).retention)
        for model, fields in [
            (CommentCase, dict(phone="")),
            (Delivery, dict(payload="")),
            (Message, dict(body="", decision=None)),
            (Processed, dict(trace=None)),
            (Event, dict(payload="")),
            (Lead, dict(query="")),
            (Notice, dict(preview="")),
            (Audit, dict(detail="")),
        ]:
            db.query(model).filter(model.created < cutoff).update(fields)
        for t in db.query(Thread).filter(Thread.updated < cutoff):
            c = db.get(Customer, t.customer)
            c.contact_name = c.username = ""
            c.name = "Expired"
            c.phone = ""
            c.consent = "unknown"
            c.external = "expired-" + str(c.id)
            t.pending = t.query = t.last = ""


def scheduler():
    with Session.begin() as db:
        for job in db.query(Job).filter_by(state="Running", demo=DEMO):
            recover(db, job)
    cfg_log = logging.getLogger("uvicorn.error")
    with Session() as db:
        cfg = db.get(Settings, 1)
        policy = cfg.comment_policy or {}
        cfg_log.info(
            "Meta complaints private-only active=%s apology=%s hide=%s categories=%s threshold=%s",
            bool(policy.get("enabled") and cfg.enabled and cfg.automation),
            bool(cfg.private and policy.get("apology") and approved("reply")),
            bool(cfg.auto_hide and policy.get("hide") and approved("moderate")),
            policy.get("categories"),
            policy.get("threshold"),
        )
    sched = BackgroundScheduler(timezone="UTC")
    sched.add_job(
        moderate_verified_violations,
        "interval",
        seconds=1,
        max_instances=1,
        id="verified_violation_deletion",
    )
    sched.add_job(
        recover_private, "interval", seconds=60, max_instances=1, id="private_recovery"
    )
    if DEMO:
        sched.add_job(tick, "interval", seconds=2, max_instances=1, id="dispatch")
    else:
        from apscheduler.events import EVENT_SCHEDULER_SHUTDOWN

        pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="publisher")
        sched.add_listener(
            lambda event: pool.shutdown(wait=False, cancel_futures=True),
            EVENT_SCHEDULER_SHUTDOWN,
        )
        sched.add_job(
            tick,
            "interval",
            args=[pool, BoundedSemaphore(3)],
            seconds=1,
            max_instances=1,
            id="dispatch",
        )
    sched.add_job(
        poll_if_due,
        "interval",
        seconds=3,
        coalesce=True,
        max_instances=1,
        id="youtube_comments",
    )
    if not DEMO:
        from datetime import datetime, timezone

        from app.services.facebook_live import poll as facebook_poll
        from app.workers.meta_dm import check_subscriptions
        from app.workers.meta_dm import poll as dm_poll

        sched.add_job(
            check_subscriptions,
            "interval",
            minutes=15,
            next_run_time=datetime.now(timezone.utc),
            max_instances=1,
            coalesce=True,
            id="meta_subscription_health",
        )

        sched.add_job(
            dm_poll,
            "interval",
            seconds=10,
            max_instances=1,
            coalesce=True,
            id="meta_dm_fallback",
        )

        sched.add_job(
            facebook_poll,
            "interval",
            seconds=60,
            max_instances=1,
            coalesce=True,
            id="facebook_incoming",
        )
        sched.add_job(
            poll_instagram,
            "interval",
            seconds=60,
            max_instances=1,
            coalesce=True,
            id="instagram_incoming",
        )
    if not DEMO and int(env("META_SYNC_MINUTES", "5")) > 0:
        sched.add_job(
            poll_meta,
            "interval",
            minutes=max(2, int(env("META_SYNC_MINUTES", "5"))),
            max_instances=1,
        )
    sched.add_job(pending_notices, "interval", minutes=5, max_instances=1)
    sched.add_job(expire, "interval", hours=24)
    sched.start()
    return sched
