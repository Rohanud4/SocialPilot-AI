"""Shared rules for the inbox, moderation queue and delivery worker."""

import re
import httpx

from app.agents import provider
from app.core.config import DEMO, approved, env, reveal
from app.integrations.social import later
from app.integrations.sync import permissions
from app.models import Account, Comment, Customer, Message, Settings, Thread, now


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
    if src.status in ("Imported", "Review", "Human"):
        return "Message requires manual handling."
    if not src.source_time or not later(-3600) <= src.source_time <= later(60):
        return "Message is outside the automatic response window."
    if not preference and not automation.permitted(db, a, src, kind):
        if kind == "Private reply":
            return "Private follow-up is disabled or unverified."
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
        (r"kill you|death threat", "Threatening content"),
        (r"free money|click here|buy followers|win now|crypto giveaway", "Spam"),
        (r"send .*otp|claim .*prize", "Scam"),
        (r"https?://|www\.|bit\.ly/|t\.me/", "Suspicious link"),
        (r"\b(idiot|moron|fuck|stupid|chutiya|बेवकूफ|मूर्ख)\b", "Abusive language"),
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
        or capabilities.get("can_hide") is not False
        or c.visibility == "Hidden"
    ):
        result.append("Restore" if c.visibility == "Hidden" else "Hide")
    if (
        a.platform in ("Instagram", "YouTube")
        or (a.platform == "Facebook" and capabilities.get("can_remove") is not False)
    ) and approved("moderate"):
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
