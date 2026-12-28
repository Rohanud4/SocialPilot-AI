"""Shared rules for the inbox, moderation queue and delivery worker."""

import re

import httpx

from app.agents import provider
from app.core.config import DEMO, approved, env, reveal
from app.integrations.social import later
from app.integrations.sync import permissions
from app.models import Account, Comment, Customer, Message, Settings, Thread


def context(db, m):
    t = db.get(Thread, m.thread)
    c = db.get(Customer, t.customer)
    return t, c, db.get(Account, c.account)


def unavailable(db, src, kind, *, moderation=False):
    _, c, a = context(db, src)
    if DEMO:
        return ""
    if (
        c.external == a.page_id
        or a.demo
        or a.status != "Connected"
        or not src.external
        or not src.body
    ):
        return "Reconnect the account or refresh this message."
    public_fb = a.platform == "Facebook" and kind == "Comment" and src.kind == "Comment"
    if (
        db.query(Account).filter_by(external=c.external, demo=False).first()
        or c.external.startswith("expired-")
        or (c.external.startswith("unavailable-") and not public_fb)
    ):
        return "Cannot verify an external sender."
    features = permissions(a)["features"]
    if kind == "Comment":
        if (
            not {
                "Instagram": "Comments & moderation",
                "Facebook": "Moderation",
                "YouTube": "Videos & comments",
            }.get(a.platform)
            in features
        ):
            return "Reconnect with comment management permission."
        comment = db.query(Comment).filter_by(message=src.id).one()
        if (
            a.platform == "YouTube"
            and not moderation
            and (src.decision or {}).get("canReply") is False
        ):
            return "YouTube has disabled replies on this thread."
        if a.platform == "YouTube" and (src.decision or {}).get("youtubeMissing"):
            return "YouTube did not return this comment on the latest public sync. Reason unknown."
        if public_fb:
            caps = (src.decision or {}).get("capabilities", {})
            if (
                not re.fullmatch(r"[0-9]+(?:_[0-9]+)?", src.external)
                or not comment.post
            ):
                return "Facebook comment ID or post is missing. Sync comments."
            if not moderation and (
                caps.get("can_comment") is False
                or (
                    c.external.startswith("unavailable-")
                    and caps.get("can_comment") is not True
                    and not (src.decision or {}).get("verified_trial")
                )
            ):
                return "Facebook has not confirmed public reply access. Sync comments."
            if (
                db.query(Message)
                .join(Thread, Message.thread == Thread.id)
                .join(Customer, Thread.customer == Customer.id)
                .filter(
                    Customer.account == a.id,
                    Message.sender != "Customer",
                    Message.external == src.external,
                )
                .first()
            ):
                return "Cannot reply to our own Page."
        if comment.visibility == "Deleted":
            return "Comment deleted."
    else:
        if a.platform not in ("Instagram", "Facebook"):
            return "Private messages unavailable."
        if a.platform == "Facebook" and "Messenger" not in features:
            return "Messenger requires pages_messaging."
        if a.platform == "Instagram" and "DMs" not in features:
            return "Reconnect with instagram_manage_messages."
        if not src.source_time or src.source_time < later(
            -86400 * (7 if kind == "Private reply" else 1)
        ):
            return "Messaging window expired."
    return ""


def automatic_block(db, src, kind, *, legacy=False):
    from app.services import automation

    cfg = db.get(Settings, 1)
    t, customer, a = context(db, src)
    row = automation.channel(db, a, kind)
    if not approved("reply"):
        return "Live reply permission is off."
    # The legacy preference check is never sufficient for dispatch.
    preference = (
        legacy
        and not row
        and (
            (kind == "Comment" and cfg.auto_comments) or (kind == "DM" and cfg.auto_dms)
        )
    )
    if not cfg.enabled or not (cfg.automation or preference):
        return "AI analysis or master automation is off."
    if t.owner != "AI" or t.status != "Open":
        return "Conversation paused or under human control."
    decision = src.decision or {}
    if (
        kind == "Comment"
        and src.kind == "Comment"
        and a.platform in ("Instagram", "Facebook")
        and (
            decision.get("complaintReview")
            or src.intent == "Complaints"
            or decision.get("sentiment") == "negative"
            or decision.get("moderation_category")
            in ("Negative feedback", "Genuine complaint")
            or db.query(Comment.id)
            .filter(
                Comment.message == src.id,
                Comment.category.in_(("Negative feedback", "Genuine complaint")),
            )
            .first()
        )
    ):
        return "Complaint requires review. Public automation disabled."
    apology = (
        kind == "Private reply"
        and src.kind == "Comment"
        and decision.get("complaintApology")
    )
    if apology and (
        customer.consent == "no" or not (cfg.comment_policy or {}).get("apology")
    ):
        return "Private apology paused or contact declined."
    consent_only = (
        kind == "Private reply"
        and src.status == "Review"
        and src.kind == "Comment"
        and (src.decision or {}).get("privateConsentOnly")
        and customer.consent != "no"
    )
    if src.status in ("Imported", "Human") or (
        src.status == "Review" and not (consent_only or apology)
    ):
        return "Message requires manual handling."
    if not src.source_time or not later(-3600) <= src.source_time <= later(60):
        return "Message is outside the automatic response window."
    if (src.decision or {}).get("callbackAck"):
        policy = cfg.comment_policy or {}
        if kind == "Private reply" and src.source_time < policy.get(
            "callbackSince", ""
        ):
            return "Callback predates activation."
        if customer.consent != "yes" or not customer.phone:
            return "Callback consent unavailable."
        if not policy.get("enabled") or (
            kind == "Comment" and not policy.get("replies", True)
        ):
            return "Comment acknowledgment paused."
    if not preference and not automation.permitted(db, a, src, kind):
        if kind == "Private reply":
            if (src.decision or {}).get("callbackAck"):
                if customer.consent != "yes":
                    return "Callback consent unavailable."
                if not (cfg.comment_policy or {}).get("callbackDM"):
                    return "Private callback acknowledgments disabled."
            elif not cfg.private:
                return "Private follow-up disabled in AI settings."
            for name in ("DM", "Comment"):
                ch = automation.channel(db, a, name)
                if not ch or not ch.enabled or not ch.verified:
                    return f"{a.platform} {name} channel paused or unverified."
            return "Private reply predates activation or policy is paused."
        if not row:
            return "Prepare a live test for this channel."
        if row.test_text:
            if not automation.trial_open(row):
                return "Test expired. Prepare a new live test."
            if row.test_event is not None:
                return "Test already claimed. Check its delivery status."
            if src.source_time < row.since:
                return "Message predates the test."
            if row.test_text == automation.FIRST_ELIGIBLE:
                return "Waiting for an ordinary customer message. Old test codes are ignored."
            return "Awaiting live test. Include this channel’s current SP code once."
        if not row.enabled or not row.verified:
            return "Channel paused or awaiting live verification."
        if src.source_time < row.since:
            return "Message predates channel activation."
        return "Diagnostic code ignored on a verified channel."
    trial = (
        kind == "Comment"
        and a.platform == "Facebook"
        and row
        and row.test_text != automation.FIRST_ELIGIBLE
        and automation.matches(row, src)
    )
    public_target = (
        a.platform == "Facebook"
        and kind == "Comment"
        and (src.decision or {}).get("public_target")
    )
    if not trial and not public_target and customer.external.startswith("unavailable-"):
        return "Cannot verify an external sender."
    return unavailable(db, src, kind)


def automatic(db, src, kind):
    return not automatic_block(db, src, kind, legacy=True)


def key(msg, kind):
    return f"{msg.event}:{kind}"


def risk(text):
    for pattern, category in [
        (
            r"kaam\s+(?:nahi|nahin|nhi)\s+kar|काम करत नाही|broken|defect|refund|damaged|not working|poor quality|खराब|तुट|kharab|काम नहीं|चालत नाही",
            "Genuine complaint",
        ),
        (
            r"kill you|death threat|जान से मार|जीवे मार|jaan se maar",
            "Threatening content",
        ),
        (r"keep harassing|stalk you|पीछा करूँगा|पाठलाग करीन", "Harassment"),
        (
            r"(?:otp|ओटीपी).*(?:send|share|भेज|पाठव)|(?:prize|इनाम|बक्षीस).*(?:https?://|bit\.ly/)",
            "Scam",
        ),
        (
            r"free money|click here|buy followers|win now|crypto giveaway|पैसे कमाओ|मोफत पैसे|फ्री फॉलोअर्स",
            "Spam",
        ),
        (r"send .*otp|claim .*prize", "Scam"),
        (r"https?://|www\.|bit\.ly/|t\.me/", "Suspicious link"),
        (
            r"\b(idiot|moron|fuck|stupid|chutiya|bewakoof)\b|बेवकूफ|मूर्ख|हरामखोर",
            "Abusive language",
        ),
        (
            r"bad (?:product|quality)|product is bad|घटिया|निकृष्ट|bakawas|bakwas|disappoint|hate|worst|बेकार",
            "Negative feedback",
        ),
    ]:
        if re.search(pattern, text, re.IGNORECASE):
            return category


def feedback(text):
    if re.search(
        r"\b(?:ach+a|accha|good|great|love|thank|excellent)\b|अच्छा|छान|उत्तम", text, re.I
    ) and not re.search(r"\b(not|nahi|nhi)\b", text, re.I):
        return "Positive feedback"
    if re.search(r"\b(price|cost|kitne|kitna)\b|कीमत|किंमत", text, re.I):
        return "Sales inquiry"


def intent_label(category, intent, text):
    if category == "Genuine complaint":
        return (
            "Technical complaint"
            if re.search("working|kaam|काम|चालत", text, re.I)
            else "Product complaint"
        )
    return {
        "Negative feedback": "Product dissatisfaction",
        "Positive feedback": "Appreciation",
        "Sales inquiry": "Product inquiry · potential sales lead",
    }.get(category, intent)


def severity(category):
    if category in ("Threatening content", "Harassment", "Scam", "Abusive language"):
        return "High"
    if category in ("Spam", "Suspicious link", "Unclear content", "Genuine complaint"):
        return "Medium"
    return "Low"


def sentiment(category, model=None):
    if category in (
        "Genuine complaint",
        "Negative feedback",
        "Threatening content",
        "Abusive language",
        "Harassment",
    ):
        return "negative"
    return (
        model.sentiment
        if model
        else "positive"
        if category == "Positive feedback"
        else "neutral"
    )


def classify(db, m, c, use_model=False):
    text = reveal(m.body)
    t, customer, a = context(db, m)
    model = None
    if use_model:
        try:
            history = [
                v.intent
                for v in db.query(Message)
                .filter(
                    Message.thread == t.id,
                    Message.id < m.id,
                    Message.sender == "Customer",
                )
                .order_by(Message.id.desc())
                .limit(5)
            ]
            model = provider.analyze(text, history)
        except (ValueError, KeyError, IndexError, httpx.HTTPError):
            model = None
    cat = risk(text) or (
        model.moderation_category if model else feedback(text) or "General inquiry"
    )
    if cat == "General inquiry":
        cat = feedback(text) or cat
    m.language = model.language if model else provider.detect(text)
    m.intent = (
        "Complaints"
        if cat == "Genuine complaint"
        else "Sales"
        if cat == "Sales inquiry"
        else "Feedback"
        if cat in ("Negative feedback", "Positive feedback")
        else model.intent
        if model
        else "General Support"
    )
    score = model.confidence if model and model.moderation_category == cat else None
    c.confidence = str(score) if score is not None else ""
    c.category = cat
    c.reason = (
        cat + " · " + ("AI" if model and model.moderation_category == cat else "Rules")
    )
    if cat == "Genuine complaint" and not t.manual:
        t.department = 2
    if c.status == "Visible" and (
        severity(cat) != "Low"
        or (
            model
            and (
                model.moderation_action != "allow"
                or (score is not None and score < 0.75)
            )
        )
    ):
        c.status = "Review"
    suggestion = ""
    if m.language in provider.copy and (
        severity(cat) == "Low" or cat == "Genuine complaint"
    ):
        idx = (
            6
            if m.intent == "Feedback" or (customer.phone and customer.consent == "yes")
            else 7
            if customer.consent == "no"
            else 1
            if a.platform != "YouTube"
            else 8
            if env("CONTACT_URL", "").startswith("https://")
            else 6
        )
        suggestion = provider.reply(
            m.language, idx, cat in ("Negative feedback", "Genuine complaint")
        )
        if idx == 1 and cat == "Genuine complaint":
            suggestion = provider.complaint_reply(m.language, suggestion)
        if a.platform == "Facebook" and cat in (
            "Negative feedback",
            "Genuine complaint",
        ):
            suggestion = provider.feedback_reply(m.language, suggestion)
    m.decision = {
        **(m.decision or {}),
        "sentiment": sentiment(cat, model),
        "customer_reply": suggestion,
        "source": "AI" if model else "Rules",
    }
    return m.decision


def deletion_candidate(cfg, platform, c, m):
    p = cfg.comment_policy or {}
    text = reveal(m.body)
    # Do not act on reports of scams, quoted abuse or mixed product feedback.
    protected = re.search(
        r"\b(?:refund|replacement|return|order|delivery|delivered|damaged?|faulty|defective|broken|unhappy|quality|review|reported?|received|customer service|beware|warning|complaint|scammed|bad product|not working|poor service|kharab|ghatiya)\b|खराब|तुट|टूट|निकृष्ट|शिकायत|तक्रार|रिफंड",
        text,
        re.I,
    )
    return bool(
        approved("moderate")
        and cfg.auto_hide
        and cfg.enabled
        and cfg.automation
        and p.get("enabled")
        and p.get("apology")
        and p.get("deleteViolations")
        and not p.get("manual", True)
        and p.get("deleteSince")
        and m.source_time
        and m.source_time >= p["deleteSince"]
        and platform in ("Instagram", "Facebook")
        and not protected
        and c.category
        in ("Spam", "Scam", "Abusive language", "Harassment", "Threatening content")
        and c.category in p.get("deleteCategories", [])
        and float(c.confidence or 0) >= max(0.9, float(p.get("threshold", 0.9)))
        and risk(text) == c.category
    )


def feedback_removal(cfg, platform, c, m):
    p = cfg.comment_policy or {}
    if not (
        approved("moderate")
        and cfg.auto_hide
        and cfg.enabled
        and cfg.automation
        and p.get("enabled")
        and p.get("negative")
        and p.get("tickets")
        and p.get("apology")
        and p.get("deleteViolations")
        and not p.get("manual", True)
        and p.get("deleteSince")
        and m.source_time
        and m.source_time >= p["deleteSince"]
        and platform in ("Instagram", "Facebook")
        and "Negative product feedback" in p.get("deleteCategories", [])
        and c.post
        and c.post in [k.strip() for k in p.get("feedbackScope", "").split(",")]
        and c.category in ("Genuine complaint", "Negative feedback")
    ):
        return False
    trial = p.get("feedbackTrial")
    if trial and not (
        platform == "Instagram"
        and trial.get("thread") == m.thread
        and trial.get("post") == c.post
        and trial.get("text") == reveal(m.body).strip()
        and m.source_time <= trial.get("until", "")
        and later(0) <= trial.get("until", "")
    ):
        return False
    text = " ".join(reveal(m.body).casefold().split())
    if re.search(
        r"\b(?:damag\w*|broken|refund|replacement|defect\w*|unsafe|injury|return|don.t|not delete|never|unless|if|nahi|mat)\b|रिफंड|टूट|तुट|परतावा|नको|मत |नहीं|नाही",
        text,
    ):
        return False
    return bool(
        re.search(
            r"(?:^|[.!।]\s*)(?:please (?:delete|remove) (?:this|my) comment|mera comment delete karo|कृपया मेरी टिप्पणी हटाएं|कृपया माझी टिप्पणी हटवा)[.!। ]*$",
            text,
        )
    )


SUBMITTED_PRIVATE_REPLY = ("Sent", "Delivery Verified", "Delivered", "Read")


def violation_delete_allowed(db, c, m, case, dm):
    cfg = db.get(Settings, 1)
    thread, customer, account = context(db, m)
    return bool(
        case
        and case.kind == "Complaint"
        and case.status not in ("Closed", "Resolved")
        and case.context.get("deletionPolicy")
        == (cfg.comment_policy or {}).get("deleteSince")
        and thread.owner == "AI"
        and customer.consent != "no"
        and case.comment == c.id
        and case.private_message == dm.id
        and m.event == dm.event
        and dm.thread == m.thread
        and dm.kind == "Private reply"
        and dm.sender == "AI"
        and dm.external
        and dm.status in SUBMITTED_PRIVATE_REPLY
        and (m.decision or {}).get("complaintApology")
        and (
            (
                case.category == c.category
                and deletion_candidate(cfg, account.platform, c, m)
            )
            or (
                case.context.get("feedbackRemoval")
                and case.category
                in ("Quality", "Negative feedback", "Genuine complaint")
                and feedback_removal(cfg, account.platform, c, m)
            )
        )
        and not deletion_block(db, c, m, accepted_apology=dm.id)
    )


def queue_violation_delete(db, dm):
    from sqlalchemy import update
    from app.models import CommentCase, Review, queue
    from app.services.security import add

    case = db.query(CommentCase).filter_by(private_message=dm.id).first()
    if not case:
        return
    c = db.get(Comment, case.comment)
    m = db.get(Message, c.message)
    if not violation_delete_allowed(db, c, m, case, dm):
        return
    if db.query(Review).filter_by(comment=c.id, action="Delete").first():
        return
    if not db.execute(
        update(Comment)
        .where(
            Comment.id == c.id,
            Comment.visibility != "Deleted",
            Comment.status.notin_(("Queued", "Deleted", "Failed")),
        )
        .values(status="Queued")
    ).rowcount:
        return
    review = add(
        db,
        Review(
            comment=c.id,
            action="Delete",
            actor="Violation policy",
            authorized=True,
            result="Queued",
        ),
    )
    queue(db, "moderate", review.id)


def deletion_block(db, c, m, *, accepted_apology=None):
    from app.models import CommentCase

    if not m.body or not reveal(m.body):
        return "Original comment unavailable for review."
    confirmed_statuses = SUBMITTED_PRIVATE_REPLY[1:]
    case = db.query(CommentCase).filter_by(comment=c.id).first()
    if case and case.parent:
        head = db.get(CommentCase, case.parent)
    else:
        head = case
    if case and (case.private_message or case.kind == "Complaint"):
        dm = (
            db.get(Message, case.private_message or head.private_message)
            if case.private_message or head.private_message
            else None
        )
        if (
            not dm
            or not dm.external
            or (
                dm.status not in confirmed_statuses
                and not (dm.id == accepted_apology and dm.status == "Sent")
            )
        ):
            return "Verify the private reply before deleting this comment."
    if (
        db.query(Message)
        .filter(
            Message.event == m.event,
            Message.kind == "Private reply",
            Message.status.in_(("Queued", "Sending", "Sent", "Review")),
            Message.id != (accepted_apology or 0),
        )
        .first()
    ):
        return "Private delivery pending or uncertain."
    if (m.decision or {}).get("deleteUnconfirmed"):
        return "Previous deletion unconfirmed. Check Meta before retrying."
    return ""


def actions(db, c, m):
    if (
        c.visibility == "Deleted"
        or c.status in ("Queued", "Deleted")
        or unavailable(db, m, "Comment", moderation=True)
    ):
        return []
    a = context(db, m)[2]
    result = []
    capabilities = (m.decision or {}).get("capabilities", {})
    if (DEMO or env("ALLOW_MANUAL_MODERATION", "false").lower() == "true") and (
        a.platform != "Facebook"
        or capabilities.get("can_hide")
        or c.visibility == "Hidden"
    ):
        result.append("Restore" if c.visibility == "Hidden" else "Hide")
    if (
        (
            a.platform == "Instagram"
            or (a.platform == "Facebook" and capabilities.get("can_remove"))
        )
        and approved("moderate")
        and not deletion_block(db, c, m)
    ):
        result.append("Delete")
    return result


def repeated(db, msg, body):
    # Separate provider event IDs can carry the same turn. Avoid answer loops.
    recent = (
        db.query(Message)
        .filter(
            Message.thread == msg.thread,
            Message.kind == msg.kind,
            Message.sender != "Customer",
            Message.created >= later(-900),
            Message.status.in_(
                [
                    "AI Generated",
                    "Sending",
                    "Queued",
                    "Sent",
                    "Delivery Verified",
                    "Review",
                ]
            ),
        )
        .limit(12)
    )
    if msg.kind == "Comment":
        source = db.query(Comment).filter_by(message=msg.id).first()
        if (
            source
            and source.post
            and not (msg.decision or {}).get("youtubeRoot")
            and context(db, msg)[2].platform in ("Facebook", "Instagram")
        ):
            # A matching template on another post is not a retry of this comment.
            same_post = (
                db.query(Message.event)
                .join(Comment, Comment.message == Message.id)
                .filter(Message.thread == msg.thread, Comment.post == source.post)
            )
            recent = recent.limit(None).filter(Message.event.in_(same_post)).limit(12)
    root = (msg.decision or {}).get("youtubeRoot")
    if root:
        # One inbox thread can span many YouTube videos. Equal templates do
        # not mean equal customer turns. Event IDs still guard every replay.
        source_ids = [m.event for m in recent if reveal(m.body) == body]
        if not source_ids:
            return False
        for src in db.query(Message).filter(
            Message.event.in_(source_ids), Message.sender == "Customer"
        ):
            if ((src.decision or {}).get("youtubeRoot") or src.external) == root and (
                reveal(src.body).strip().casefold()
                == reveal(msg.body).strip().casefold()
            ):
                return True
        return False
    return any(reveal(m.body) == body for m in recent)
