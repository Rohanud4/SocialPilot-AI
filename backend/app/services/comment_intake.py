"""Opt-in Meta comment triage. Pending contacts never enter the notification queue."""

import re
from typing import Literal

from pydantic import Field

from app.core.config import DEMO, approved, reveal, seal
from app.models import (
    Audit,
    Comment,
    CommentCase,
    Consent,
    Dept,
    Message,
    Post,
    Product,
    Publication,
    Review,
    queue,
)
from app.schemas import Input
from app.services import collection, interests
from app.services import engagement as eng
from app.services.security import add, mask, public_number

RISK = (
    "Spam",
    "Scam",
    "Abusive language",
    "Harassment",
    "Threatening content",
    "Suspicious link",
)


class Policy(Input):
    enabled: bool = False
    leads: bool = True
    extract: bool = True
    products: bool = True
    dedup: bool = True
    negative: bool = True
    tickets: bool = True
    assign: bool = True
    replies: bool = True
    manual: bool = True
    apology: bool = False
    consentDM: bool = False
    callbackDM: bool = False
    callbackSince: str = ""
    hide: bool = False
    deleteViolations: bool = False
    feedbackTrial: dict = Field(default_factory=dict, exclude=True)
    feedbackScope: str = Field(default="", max_length=1000, pattern=r"^[0-9_, ]*$")
    deleteCategories: list[
        Literal[
            "Spam",
            "Scam",
            "Abusive language",
            "Harassment",
            "Threatening content",
            "Negative product feedback",
        ]
    ] = Field(default_factory=list)
    deleteSince: str = ""
    threshold: float = Field(default=0.9, ge=0.75, le=1)
    categories: list[
        Literal["Spam", "Scam", "Abusive language", "Harassment", "Threatening content"]
    ] = ["Spam", "Scam"]
    cooldown: int = Field(default=1440, ge=15, le=10080)
    hourly: int = Field(default=20, ge=1, le=100)
    retries: int = Field(default=2, ge=0, le=5)
    language: Literal["Auto", "English", "Hindi", "Marathi", "Hinglish"] = "Auto"
    tone: Literal["Professional", "Warm"] = "Professional"
    signature: str = Field(default="Team Shoption", pattern=r"^[\w .-]{1,50}$")
    englishApology: str = Field(default="", max_length=350)


def active(x):
    return (
        x.comment
        and x.e.platform in ("Instagram", "Facebook")
        and (x.cfg.comment_policy or {}).get("enabled")
    )


def classify_case(x):
    if not active(x):
        return "Existing workflow"
    p = x.cp = Policy(**x.cfg.comment_policy)
    x.pub = (
        x.db.query(Publication).filter_by(account=x.a.id, external=x.e.post).first()
        if x.e.post
        else None
    )
    post = x.db.get(Post, x.pub.post) if x.pub else None
    x.caption = mask(post.caption)[:500] if post else ""
    x.comment.product = None
    if p.products:
        catalog = x.db.query(Product).all()

        def match(text):
            return [
                i
                for i in catalog
                if i.name
                and re.search(r"(?<!\w)" + re.escape(i.name) + r"(?!\w)", text, re.I)
            ]

        candidates = match(x.e.text)
        if not candidates and x.e.product:
            candidates = [i for i in catalog if i.id == x.e.product]
        if not candidates and post:
            candidates = [i for i in catalog if i.id == post.product] or match(
                post.caption or ""
            )
        x.product = candidates[0] if len(candidates) == 1 else None
        x.label = x.product.name if x.product else ""
    else:
        x.product = None
        x.label = ""
    x.case_category = ""
    t = x.t
    for category, pattern in [
        ("Damage", r"damag|broken|टूट|तुट|क्षतिग्रस्त|toot gaya"),
        ("Refund", r"refund|रिफंड|परतावा"),
        (
            "Delivery",
            r"(delivery|parcel|order|डिलीवरी|डिलिव्हरी).*(late|delay|missing|never|not received|उशीर|देर)|late delivery",
        ),
        ("Service", r"(poor|bad|terrible|खराब) service|service.*not good"),
        (
            "Quality",
            r"quality.*(poor|bad|not good|खराब|अच्छी नहीं)|bad product|poor quality|खराब|घटिया|not working|kaam nahi|निकृष्ट",
        ),
    ]:
        if re.search(pattern, t) and p.negative:
            x.case_category = category
            x.intent = "Complaints"
            break
    if (
        p.negative
        and not x.case_category
        and re.search(
            r"\b(?:terrible|awful|useless|disappointed|disappointing|faulty|pathetic|waste of money|not good|very bad|very poor|bekar|bakwas|ghatiya|kharab|ac+h+a nahi)\b|बेकार|बकवास|वाईट|खूप वाईट|पैसे वाया|अच्छा नहीं|नाराज़|निराश|काम करत नाही",
            t,
        )
    ):
        x.intent = "Complaints"
        x.case_category = "Quality"
    if not x.case_category and x.intent != "Complaints":
        for category, pattern in [
            ("Callback", r"call me|contact me|call karo|कॉल कर|संपर्क कर"),
            ("Price", r"price|ptrice|kitna|किंमत|कीमत|भाव"),
            ("Availability", r"available|in stock|उपलब्ध"),
            ("Specifications", r"specification|features|स्पेसिफिकेशन"),
            ("Purchase", r"interested|buy|purchase|chahiye|चाहिए|पाहिजे|खरीद|खरेदी"),
        ]:
            if re.search(pattern, t):
                x.case_category = category
                x.intent = "Sales"
                break
    if x.intent in ("Sales", "Complaints") and not x.th.manual:
        x.dep = x.db.get(Dept, 1 if x.intent == "Sales" else 2)
    x.msg.intent = x.intent
    return x.case_category or x.intent


def log(x, action, row):
    x.db.add(
        Audit(
            action=action,
            detail=f"Case #{row.id} · comment #{x.comment.id}",
            platform=x.a.platform,
            department=row.department,
        )
    )


def contact_details(text):
    # Only use the original provider text. Handles must not contribute digits.
    clean = re.sub(r"(?<!\w)@[\w.]+", " ", text.casefold())
    clean = " ".join(clean.split())
    if collection.declined(clean) or re.search(
        r"\b(?:no|never|not|don't|dont|nahi|nhi|mat|unless|if|his|her|friend|their|third party)\b|नाही|मत|नको|नहीं|नका",
        clean,
    ):
        return "", False
    number = collection.private_number(clean)
    if not number:
        return "", False
    words = " ".join(re.sub(r"[\d\s+():,./!?-]+", " ", clean).split())
    explicit = re.fullmatch(
        r"(?:i am interested |interested )?(?:please )?(?:(?:call|contact) me(?: (?:on|at)(?: (?:this|my) number)?)?|(?:mujhe |is number (?:par|pe) )?(?:call|contact) karo|मुझे कॉल करें|मला कॉल करा)(?: please)?",
        words,
    )
    from app.services.direct_consent import permitted

    return number, bool(explicit or permitted(clean))


def acknowledgment(lang, assigned):
    replies = {
        "English": (
            "Thank you! We received your callback request.",
            "Our sales team will be in touch.",
        ),
        "Hinglish": (
            "Shukriya! Aapki callback request mil gayi hai.",
            "Hamari sales team aapse contact karegi.",
        ),
        "Hindi": (
            "धन्यवाद! हमें आपकी कॉल की विनती मिली है।",
            "हमारी बिक्री टीम आपसे संपर्क करेगी।",
        ),
        "Marathi": (
            "धन्यवाद! तुमची कॉलबॅक विनंती मिळाली आहे.",
            "आमची विक्री टीम तुमच्याशी संपर्क साधेल.",
        ),
    }
    received, promise = replies.get(lang, replies["English"])
    return received + (" " + promise if assigned else "")


def persist_consent(x, lead, number):
    x.c.phone = seal(number)
    x.c.consent = "yes"
    stamp = x.msg.source_time or x.msg.created
    x.db.add(Consent(customer=x.c.id, source=x.e.event, decision="yes", created=stamp))
    lead.capture = {
        **(lead.capture or {}),
        "consentAt": stamp,
        "consentEvent": x.event.id,
        "consentCustomer": x.c.id,
    }
    if not x.th.pending or (
        x.th.pending == "Sales" and x.th.product == x.comment.product
    ):
        x.th.pending = ""
        x.th.intake = "Completed"


def intake(x):
    if not hasattr(x, "cp"):
        return "Existing workflow"
    p = x.cp
    c = x.comment
    db = x.db
    risk = c.category in RISK or eng.risk(x.t) in RISK
    complaint = (
        x.intent == "Complaints"
        or c.category in ("Negative feedback", "Genuine complaint")
        or eng.risk(x.t) in ("Negative feedback", "Genuine complaint")
        or x.decision.sentiment == "negative"
        and not risk
    )
    # Select permanent moderation only for new events under a separately
    # authorized policy. A genuine product complaint always takes precedence.
    delete_candidate = bool(
        not complaint
        and risk
        and p.negative
        and p.tickets
        and p.apology
        and eng.deletion_candidate(x.cfg, x.e.platform, c, x.msg)
    )
    feedback_candidate = bool(
        complaint
        and not risk
        and x.case_category in ("", "Quality")
        and eng.feedback_removal(x.cfg, x.a.platform, c, x.msg)
    )
    trial = p.feedbackTrial
    if trial:
        # Scope a single disposable test to the authenticated provider identity,
        # Reel, exact text and activation window. The thread lock serializes claims.
        feedback_candidate = (
            feedback_candidate
            and not db.query(CommentCase.id)
            .filter(
                CommentCase.thread == x.th.id,
                CommentCase.context["trialSince"].as_string() == p.deleteSince,
            )
            .first()
        )
    if delete_candidate:
        complaint = True
        x.case_category = c.category
    if complaint:
        x.intent = x.msg.intent = x.decision.intent = "Complaints"
        x.msg.decision = {**(x.msg.decision or {}), "complaintReview": True}
        if not x.th.manual:
            x.dep = db.get(Dept, 2)
            x.decision.department = x.dep.name
    number, requested = x.comment_contact if p.extract else ("", False)
    sales = bool(
        p.leads and (x.intent == "Sales" or number) and not complaint and not risk
    )
    if not sales or x.c.consent == "no" or not interests.known(x):
        number = ""
    conflict = bool(number and x.c.phone and reveal(x.c.phone) != number)
    x.contact_conflict = conflict
    consent = bool(number and requested and not conflict)
    if number and not x.c.phone:
        x.c.phone = seal(number)
        x.c.consent = "unknown"
    if consent:
        x.case_category = "Callback"
        if "मला" in x.t:
            x.lang = "Marathi"
        elif "मुझे" in x.t:
            x.lang = "Hindi"
        elif "karo" in x.t:
            x.lang = "Hinglish"
        x.msg.language = x.decision.language = x.lang
    category = x.case_category or c.category
    kind = (
        "Complaint"
        if complaint and p.negative and p.tickets
        else "Lead"
        if sales
        else "Review"
        if x.review or risk
        else "Feedback"
    )
    dep = (
        x.th.department
        if x.th.manual
        else (2 if complaint else 1 if sales else None)
        if p.assign
        else None
    )
    if dep and not db.get(Dept, dep).enabled:
        dep = None
    state = (
        "New"
        if kind == "Complaint"
        else (
            "Confirmed"
            if consent
            else "Declined"
            if x.c.consent == "no"
            else "Pending Consent"
        )
        if sales
        else "Review"
        if x.review
        else "Retained"
    )
    if sales:
        x.intent = x.msg.intent = x.decision.intent = "Sales"
        if dep:
            x.dep = db.get(Dept, dep)
            x.decision.department = x.dep.name
    capture_inquiry = bool(
        sales
        and x.c.consent != "no"
        and (
            number
            or (
                not public_number(x.e.text)
                and (x.case_category != "Callback" or not re.search(r"\d", x.t))
                and not collection.declined(x.t)
            )
        )
    )
    lead = (
        interests.register(x, dep, consent, inquiry=capture_inquiry) if sales else None
    )
    if consent and lead and dep and not lead.department:
        lead.department = dep
    authorized = consent or (sales and not conflict and interests.covered(x, lead))
    if authorized:
        state = "Confirmed"
    previous = None
    if p.dedup and kind in ("Lead", "Complaint"):
        for prior in (
            db.query(CommentCase)
            .filter_by(thread=x.th.id, kind=kind, parent=None)
            .filter(
                ~CommentCase.status.in_(["Closed", "Resolved", "Declined", "Converted"])
            )
            .order_by(CommentCase.id.desc())
        ):
            if prior.context.get("product") != x.comment.product:
                continue
            if sales and prior.lead and (not lead or prior.lead != lead.id):
                continue
            if not c.product and prior.context.get("post") != c.post:
                continue
            if kind == "Complaint" and prior.category != category:
                continue
            if prior.phone and number and reveal(prior.phone) != number:
                continue
            previous = prior
            break
    row = x.case = add(
        db,
        CommentCase(
            comment=c.id,
            thread=x.th.id,
            lead=lead.id if lead else None,
            department=dep,
            kind=kind,
            category=category,
            priority="High"
            if category in ("Damage", "Refund", "Threatening content")
            else "Normal",
            parent=previous.id if previous else None,
            status=state,
            phone=seal(number) if number and x.c.consent != "no" else "",
            consent="yes" if authorized else "no" if x.c.consent == "no" else "unknown",
            context=dict(
                caption=x.caption,
                product=c.product,
                post=c.post,
                url=x.pub.url if x.pub else "",
                existing=bool(x.history),
                source=x.mode,
                deletionPolicy=p.deleteSince
                if delete_candidate or feedback_candidate
                else "",
                feedbackRemoval=bool(feedback_candidate),
                trialSince=p.deleteSince if feedback_candidate and trial else "",
            ),
        ),
    )
    head = previous or row
    if lead:
        head.lead = lead.id
    if previous and number and row.phone:
        previous.phone = row.phone
    if complaint or risk:
        db.add(
            Review(
                comment=c.id,
                action="Review",
                actor="Policy",
                result="Review required · " + category,
            )
        )
    if c.product:
        log(x, "Product identified", row)
    log(x, "Follow-up recorded" if previous else kind + " recorded", row)
    if kind in ("Lead", "Complaint") and dep:
        x.th.department = dep
        log(x, "Department assigned", row)
    if sales and consent:
        if lead.thread != x.th.id:
            x.review = True
            x.msg.status, x.msg.error = "Review", "Verify linked identity before contact."
            return kind
        persist_consent(x, lead, number)
        from app.services.notification import notification

        destination = x.db.get(Dept, lead.department) if lead.department else None
        if approved("notify") and destination and destination.name == lead.intent == "Sales":
            notification(x.db, destination, lead)
        head.consent = "yes"
        head.status = "Confirmed"
        log(x, "Callback consent received", row)
        row.lead = head.lead
        from app.services.catalogue_data import THANKS

        x.callback_ack = THANKS["English"] if lead.department else acknowledgment(x.lang, False)
        x.final_lead = lead
        x.decision.intent = "Sales"
        x.decision.department = x.dep.name
        x.th.intake = "Completed"
        x.msg.decision = {**(x.msg.decision or {}), "callbackAck": True}
        # Only a fixed, non-sensitive acknowledgment may pass the phone review.
        x.review = False
        x.msg.status, x.msg.error = "Processing", ""
        c.status, c.action = "Visible", "allow"
        x.decision.next_action = "reply"
        x.decision.moderation_action = "allow"
        x.decision.contact_available = True
    if (
        sales
        and number
        and not authorized
        and not p.manual
        and p.consentDM
        and not eng.risk(x.t)
        and (
            not x.model
            or (
                x.model.moderation_action == "allow"
                and (x.model.confidence or 0) >= p.threshold
            )
        )
        and x.lang in collection.LANGS
        and (c.category == "Sales inquiry" or (number and x.th.pending == "Sales"))
        and not x.c.external.startswith("unavailable-")
    ):
        x.msg.decision = {**(x.msg.decision or {}), "privateConsentOnly": True}
    if (
        complaint
        or risk
        or (public_number(x.e.text) and not consent)
        or (not consent and c.confidence and float(c.confidence) < p.threshold)
    ):
        x.review = True
        x.msg.status = "Review"
        x.msg.error = (
            "Complaint · review only, no public reply"
            if complaint
            else "Conflicting contact number · review identity"
            if conflict
            else "Contact captured · pending consent"
            if number
            else "Comment requires review · " + c.category
        )
        c.status = "Review"
        c.action = "review"
        x.decision.next_action = "review"
    if (
        risk
        and not complaint
        and not p.manual
        and p.hide
        and x.cfg.automation
        and x.cfg.enabled
        and x.cfg.auto_hide
        and approved("moderate")
        and c.category in p.categories
        and float(c.confidence or 0) >= max(0.90, p.threshold)
        and eng.later(-3600) <= x.msg.source_time <= eng.later(60)
        and not eng.unavailable(db, x.msg, "Comment", moderation=True)
    ):
        c.action = "hide"
        c.status = "Queued"
        r = add(db, Review(comment=c.id, action="Hide", actor="Policy"))
        queue(db, "moderate", r.id)
        log(x, "Hide queued", row)
    if (
        sales
        and not authorized
        and not risk
        and (not x.th.pending or x.th.pending == "Sales")
        and x.c.consent != "no"
        and not x.th.manual
        and not x.c.external.startswith("unavailable-")
    ):
        x.th.pending = "Sales"
        x.th.product = c.product
        x.th.product_text = x.label
        x.th.query = mask(x.e.text)[:400]
        x.th.summary = collection.summary("Sales", x.label, x.th.query)
        x.th.intake = "Awaiting consent" if x.c.phone else "Awaiting phone number"
    if (complaint or sales and not authorized and x.c.consent != "no") and (
        not risk or delete_candidate
    ):
        if complaint and kind == "Complaint" and x.c.consent != "no":
            x.msg.decision = {**x.msg.decision, "complaintApology": True}
            if (
                previous
                and previous.private_message
                and not row.context.get("trialSince")
            ):
                prior_dm = db.get(Message, previous.private_message)
                if prior_dm.external or (
                    prior_dm.status not in ("Draft", "Failed", "Preview")
                    and not (prior_dm.decision or {}).get("stoppedBeforeDispatch")
                ):
                    log(x, "Existing apology retained", row)
                    x.decision.moderation_action = c.action
                    return kind
            private(x, row, True)
        elif not complaint:
            private(x, row, False)
    if x.review:
        x.decision.moderation_action = c.action
    return kind


def private(x, row, complaint):
    p = x.cp
    lang = x.lang if p.language == "Auto" else p.language
    product = mask(x.label)
    from app.services.capture import disclosure, prompt_evidence

    apologies = {
        "English": "Hi! We noticed your recent comment on our post. We sincerely apologize for the inconvenience caused. We would like to resolve your concern.",
        "Hindi": "नमस्ते! हमने अपनी पोस्ट पर आपकी टिप्पणी देखी। आपको हुई असुविधा के लिए हम दिल से माफ़ी चाहते हैं। हम आपकी समस्या सुलझाना चाहते हैं।",
        "Marathi": "नमस्कार! आमच्या पोस्टवरील तुमची प्रतिक्रिया आम्ही पाहिली. झालेल्या गैरसोयीबद्दल आम्ही मनापासून दिलगीर आहोत. आम्हाला तुमची अडचण सोडवायची आहे.",
        "Hinglish": "Hi! Humne apni post par aapka comment dekha. Aapko hui pareshani ke liye hum dil se maafi chahte hain. Hum aapki problem solve karna chahte hain.",
    }
    ask = {
        "English": "Which product are you interested in?",
        "Hindi": "आपको कौन सा प्रोडक्ट चाहिए?",
        "Marathi": "तुम्हाला कोणते उत्पादन हवे आहे?",
        "Hinglish": "Aapko kaunsa product chahiye?",
    }
    body = apologies.get(lang, "") if complaint else disclosure(
        "Sales", lang, saved=bool(x.c.phone and x.c.consent == "yes")
        and not getattr(x, "contact_conflict", False)
    )
    if not body and not getattr(x, "callback_ack", ""):
        return
    greeting = {
        "English": "Hi!",
        "Hindi": "नमस्ते!",
        "Marathi": "नमस्कार!",
        "Hinglish": "Hello!",
    }
    body = (
        body
        if complaint
        else " ".join(
            filter(
                None,
                [
                    greeting.get(lang) if p.tone == "Warm" else "",
                    product + " —" if product else ask.get(lang),
                    body,
                ],
            )
        )
    )
    if complaint:
        body += "\n\n" + disclosure("Complaints", lang) + "\n\n– Team Shoption"
    db = x.db
    callback = getattr(x, "callback_ack", "")
    if callback:
        body = callback + "\n– " + p.signature
    blocked = eng.automatic_block(db, x.msg, "Private reply")
    if callback:
        if not p.callbackDM:
            blocked = "Private callback acknowledgments disabled"
    elif (complaint and not p.apology) or (
        not complaint and (p.manual or not p.consentDM)
    ):
        blocked = "Manual follow-up required"
    if x.c.external.startswith("unavailable-") or public_number(body):
        blocked = "Review identity or sensitive content"
    recent = (
        db.query(Message)
        .filter_by(kind="Private reply", sender="AI")
        .filter(Message.status.notin_(["Preview", "Draft"]))
    )
    # Unknown outcomes, pending writes and provider IDs retain the cooldown.
    from sqlalchemy import func

    recent = recent.filter(
        (Message.external != "")
        | (
            func.coalesce(
                Message.decision["stoppedBeforeDispatch"].as_boolean(), False
            )
            == False
        )
    )
    if recent.filter(
        Message.thread == x.th.id, Message.created >= eng.later(-60 * p.cooldown)
    ).first():
        if not (
            complaint
            and row.context.get("trialSince")
            and p.feedbackTrial.get("cooldownException") is True
        ):
            blocked = "Recent private reply"
    if recent.filter(Message.created >= eng.later(-3600)).count() >= p.hourly:
        blocked = "Hourly limit"
    send = not blocked and not DEMO
    msg = add(
        db,
        Message(
            thread=x.th.id,
            event=x.event.id,
            kind="Private reply",
            sender="AI",
            language=lang,
            body=seal(body),
            status="Queued" if send else "Draft",
            decision=prompt_evidence(x, body, lang) if not callback else None,
            error=blocked or "",
            reply_key=eng.key(x.msg, "Private reply") if send else None,
        ),
    )
    row.private_message = msg.id
    if not send and (callback or complaint):
        row.context = {**row.context, "manualFollowUp": True}
        row.priority = "High"
    if send:
        queue(db, "reply", msg.id)
    log(x, "Private reply queued" if send else "Manual follow-up needed", row)


def complaint_followup(x):
    """Use confirmed, same-thread outreach only. No identity inference by phone."""
    if (
        not x.dm
        or not x.capture
        or x.th.manual
        or not (x.cfg.comment_policy or {}).get("enabled")
    ):
        return
    if not (x.number or x.short) or x.intent in ("Sales", "Marketing") and not x.number:
        return
    query = (
        x.db.query(CommentCase)
        .join(Message, Message.id == CommentCase.private_message)
        .filter(
            CommentCase.thread == x.th.id,
            CommentCase.kind == "Complaint",
            Message.status.in_(("Sent", "Delivery Verified", "Delivered", "Read")),
            Message.external != "",
            Message.created >= eng.later(-86400 * 7),
        )
    )
    open_cases = {}
    for case in query:
        head = x.db.get(CommentCase, case.parent) if case.parent else case
        if head.status not in ("Closed", "Resolved"):
            open_cases[head.id] = head
    if len(open_cases) != 1 or x.th.pending not in ("", "Complaints"):
        return
    ticket = next(iter(open_cases.values()))
    latest = (
        x.db.query(Message)
        .filter(
            Message.thread == x.th.id,
            Message.id < x.msg.id,
            Message.kind.in_(("DM", "Private reply")),
            Message.sender != "Customer",
            Message.status.in_(("Sent", "Delivery Verified", "Delivered", "Read")),
        )
        .order_by(Message.id.desc())
        .first()
    )
    if not latest or (
        latest.id != ticket.private_message
        and (
            latest.kind != "DM"
            or x.th.pending != "Complaints"
            or not collection.callback_question(latest)
        )
    ):
        return
    if x.product and x.product.id != ticket.context.get("product"):
        return
    x.support_ticket = ticket
    x.intent = x.msg.intent = "Complaints"
    x.dep = x.db.get(Dept, 2)
    x.th.pending = "Complaints"
    x.th.department = 2
    pid = ticket.context.get("product")
    x.product = x.db.get(Product, pid) if pid else None
    x.label = x.product.name if x.product else ""
    x.th.product = pid
    x.th.product_text = x.label
    x.cont = True
    source = x.db.get(Message, x.db.get(Comment, ticket.comment).message)
    x.query = x.th.query = mask(reveal(source.body))[:400]
    x.th.summary = collection.summary("Complaints", x.label, x.query)
    x.msg.decision = {**(x.msg.decision or {}), "supportTicket": ticket.id}


def link_support(x):
    ticket = getattr(x, "support_ticket", None)
    if not ticket or not x.c.phone or x.c.consent == "no":
        return
    if x.number and reveal(x.c.phone) == x.number:
        ticket.phone = x.c.phone
        ticket.context = {**ticket.context, "contactEvent": x.event.id}
        ticket.consent = "unknown"
    if (
        ticket.phone
        and reveal(ticket.phone) == reveal(x.c.phone)
        and getattr(x, "explicit", False)
        and x.c.consent == "yes"
    ):
        ticket.consent = "yes"
        ticket.context = {
            **ticket.context,
            "consentEvent": x.event.id,
            "consentAt": x.msg.source_time,
        }
    if ticket.phone:
        if getattr(x, "lead", None) and x.lead.intent == "Complaints":
            ticket.lead = x.lead.id
        x.db.add(
            Audit(
                action="Complaint contact linked",
                platform=x.a.platform,
                department=2,
                detail=f"Case #{ticket.id} · event #{x.event.id}",
            )
        )


def link_private(x):
    if not (x.cfg.comment_policy or {}).get("enabled") or x.intent != "Sales":
        return
    pending = x.db.query(CommentCase).filter_by(
        thread=x.th.id, kind="Lead", status="Pending Consent", parent=None
    )
    matches = [
        r
        for r in pending
        if (not r.phone or reveal(r.phone) == reveal(x.c.phone))
        and (not r.context.get("product") or r.context["product"] == x.lead.product)
    ]
    if len(matches) == 1:
        r = matches[0]
        r.lead = x.lead.id
        r.status = "Confirmed"
        r.consent = "yes"
        r.phone = x.c.phone
        x.db.add(
            Audit(
                action="Private consent linked",
                platform=x.a.platform,
                detail=f"Case #{r.id}",
                department=r.department,
            )
        )


def restore_callback(db, message_id, username):
    """Restore a reviewed Instagram case from encrypted evidence. No dispatch."""
    from types import SimpleNamespace

    from app.models import Account, Comment, Customer, Event, Thread
    from app.schemas import Incoming

    m = (
        db.query(Message)
        .filter_by(id=message_id, kind="Comment", sender="Customer")
        .with_for_update()
        .one()
    )
    event = db.get(Event, m.event)
    e = Incoming.model_validate_json(reveal(event.payload))
    th = db.get(Thread, m.thread)
    c = db.get(Customer, th.customer)
    a = db.get(Account, c.account)
    comment = db.query(Comment).filter_by(message=m.id).one()
    case = (
        db.query(CommentCase)
        .filter_by(comment=comment.id, thread=th.id, kind="Lead")
        .one()
    )
    number, explicit = contact_details(e.text)
    if not (
        explicit
        and e.platform == a.platform == "Instagram"
        and a.id == event.account
        and e.customer == c.external
        and c.username == username
        and e.event == event.external == m.external
        and e.text == reveal(m.body)
        and e.post == comment.post
        and e.post
        and c.consent != "no"
        and (not c.phone or reveal(c.phone) == number)
        and not th.manual
        and db.get(Dept, 1).enabled
    ):
        raise ValueError("Callback identity, evidence or permission mismatch")
    if case.lead and m.interest_lead == case.lead and case.consent == "yes":
        return case.lead
    if (
        case.lead
        or m.interest_lead
        or db.query(Consent)
        .filter(Consent.customer == c.id, Consent.created > m.created)
        .first()
    ):
        raise ValueError("Review newer evidence before recovery")
    head = db.get(CommentCase, case.parent) if case.parent else case
    if (
        head.thread != th.id
        or head.lead
        or head.status != "Pending Consent"
        or head.context.get("post") != e.post
    ):
        raise ValueError("Review case linkage")
    product = db.get(Product, comment.product) if comment.product else None
    x = SimpleNamespace(
        db=db,
        th=th,
        c=c,
        a=a,
        e=e,
        event=event,
        comment=comment,
        msg=m,
        intent="Sales",
        product=product,
        label=product.name if product else "",
        returning=True,
        dm=False,
    )
    if interests.find(x):
        raise ValueError("Review active lead before recovery")
    lead = interests.register(x, 1, True)
    persist_consent(x, lead, number)
    th.department = 1
    for row in (case, head):
        row.phone = c.phone
        row.consent = "yes"
        row.status = "Confirmed"
        row.lead = lead.id
        row.department = 1
    m.intent = "Sales"
    m.status = "Processed"
    m.error = ""
    m.decision = {
        **(m.decision or {}),
        "contact_available": True,
        "next_action": "review",
        "historicalRecovery": True,
    }
    if case.private_message:
        dm = db.get(Message, case.private_message)
        if dm.status == "Draft" and not dm.external:
            dm.error = (
                "Historical callback recovered. Manual follow-up required. No replay."
            )
    interests.record(x)
    parent_msg = db.get(Message, db.get(Comment, head.comment).message)
    parent_msg.interest_lead = lead.id
    log(x, "Callback recovered without outbound replay", case)
    return lead.id
