import logging
import re
from threading import RLock
from types import SimpleNamespace

from langgraph.graph import END, START, StateGraph
from sqlalchemy.exc import IntegrityError

from app.agents import page_replies, provider
from app.core.config import DEMO, approved, env, reveal, seal
from app.models import (
    Account,
    Audit,
    Comment,
    Complaint,
    Consent,
    Customer,
    Dept,
    Event,
    Lead,
    Message,
    Post,
    Processed,
    Product,
    Publication,
    Review,
    Settings,
    Thread,
    now,
    queue,
)
from app.schemas import Decision
from app.schemas import Incoming as Incoming
from app.services import automation, capture, collection, comment_intake, interests
from app.services import engagement as eng
from app.services.notification import cancel_pending, notification
from app.services.security import (
    add,
    mask,
    phone,
    public_number,
    require,
    routes,
    safe_preview,
)

lock = RLock()


def validate(x):
    e = x.e
    require(
        e.kind != "DM" or e.platform != "YouTube", "YouTube has no DM endpoint", 422
    )
    require(e.customer != x.a.external, "Own event", 422)
    x.event = add(
        x.db, Event(account=x.a.id, external=e.event, payload=seal(e.model_dump_json()))
    )
    x.cfg = x.db.get(Settings, 1)
    channel = automation.channel(x.db, x.a, e.kind)
    if e.kind == "Comment" and e.platform in ("Facebook", "Instagram"):
        x.comment_contact = comment_intake.contact_details(e.text)
    x.analysis_text = automation.analysis_text(channel, e.text)
    if e.platform == "YouTube":
        # Keep the original provider body and event identity intact.
        x.analysis_text = re.sub(
            r"(?i)\b(?:ptrice|prcie|pirce|pricce|pric|prce|pice|prc|prize(?=\s+(?:kya|kitna|kitni)))\b",
            "price",
            x.analysis_text,
        )
        x.analysis_text = re.sub(
            r"(?i)\b(?:kimat|keemat|kimmat|daam|bhav)\b", "price", x.analysis_text
        )
    x.number = collection.private_number(e.text) if e.kind == "DM" else ""
    # Exclude only a currently authorized diagnostic marker from the public
    # number check. Keep all surrounding digits and the original event intact.
    public_text = e.text
    if (
        e.platform == "YouTube"
        and automation.trial_open(channel)
        and automation.test_code_matches(channel, e.text)
    ):
        public_text = automation.CODE.sub("", e.text)
    x.youtube_phone = e.platform == "YouTube" and public_number(public_text)
    x.t = x.analysis_text.lower().strip(" .!,?।")
    x.short = bool(x.t in yes | no or re.fullmatch(r"[+\d\s()./-]+", x.t))
    if e.kind == "DM":
        x.t = capture.normalize(x.t)
        if x.number and capture.contact_only(x.t):
            x.short = True
    return e.platform + " " + e.kind


def memory(x):
    db, e = x.db, x.e
    c = db.query(Customer).filter_by(account=x.a.id, external=e.customer).first()
    if not c:
        c = add(
            db,
            Customer(account=x.a.id, external=e.customer, name=e.name or "Unavailable"),
        )
    elif e.name and e.name != "Unavailable":
        c.name = e.name
    if (
        e.name
        and e.name != "Unavailable"
        and (e.platform == "Instagram" or e.name.startswith("@"))
    ):
        c.username = e.name
    th = db.query(Thread).filter_by(customer=c.id).with_for_update().first() or add(
        db, Thread(customer=c.id)
    )
    x.c, x.th = c, th
    x.history = [
        m.intent
        for m in db.query(Message)
        .filter_by(thread=th.id, sender="Customer")
        .order_by(Message.id.desc())
        .limit(5)
    ]
    x.yt_prior = None
    if e.platform == "YouTube":
        root = x.youtube_meta.get("youtubeRoot") or e.event
        # The local thread scopes the author channel. Restrict history again
        # to the original top-level comment, including pre-upgrade roots.
        turns = (
            db.query(Message)
            .filter(
                Message.thread == th.id,
                Message.sender == "Customer",
                (Message.external == root)
                | (Message.decision["youtubeRoot"].as_string() == root),
            )
            .order_by(Message.source_time.desc())
            .limit(5)
            .all()
        )
        x.yt_prior = turns[0] if turns else None
        delivered = {
            v.event: mask(reveal(v.body))[:220]
            for v in db.query(Message).filter(
                Message.event.in_([turn.event for turn in turns]),
                Message.sender != "Customer",
                Message.status.in_(["Delivery Verified", "Sent"]),
                Message.external != "",
            )
        }
        x.history = [
            {
                "intent": m.intent,
                "language": m.language,
                "query": "[private contact details]"
                if public_number(reveal(m.body))
                else mask(reveal(m.body))[:220],
                "channel_reply": delivered.get(m.event, ""),
            }
            for m in reversed(turns)
        ]
    x.returning = bool(x.history or x.c.phone or x.c.verified_root)
    capture.begin(x)
    th.last = mask(e.text)[:140]
    th.unread += 1
    if e.platform not in ("Facebook", "YouTube") or th.owner == "AI":
        th.status = "Open"
    th.updated = now()
    x.msg = add(
        db,
        Message(
            thread=th.id,
            event=x.event.id,
            kind=e.kind,
            sender="Customer",
            body=seal(e.text),
            external=e.event,
            source_time=e.time or now(),
        ),
    )
    x.comment = (
        add(db, Comment(message=x.msg.id, post=e.post, product=e.product))
        if e.kind == "Comment"
        else None
    )
    x.refused = not x.comment and (x.t in no or collection.declined(x.t) or e.consent == "no")
    if x.refused:
        cancel_pending(db, c)
        c.consent = "no"
        c.phone = ""
        th.pending = th.query = ""
        th.intake = "Completed"
        db.add(Consent(customer=c.id, decision="no", source=e.event))
    if x.youtube_phone:
        db.add(
            Audit(
                action="Public contact details detected",
                platform="YouTube",
                detail=f"Message #{x.msg.id} · no contact or consent imported.",
            )
        )
    x.msg.status = "Processing"
    if e.platform == "YouTube":
        x.msg.decision = x.youtube_meta
    if e.platform == "Facebook" and x.facebook_meta:
        x.msg.decision = x.facebook_meta
    if (
        x.comment
        and c.external.startswith("unavailable-")
        and e.platform == "Facebook"
        and (trial := automation.channel(db, x.a, "Comment"))
        and trial.test_text != automation.FIRST_ELIGIBLE
        and automation.matches(trial, x.msg)
    ):
        x.msg.decision = {"verified_trial": True}
    if x.dm and x.transfer and th.owner == "AI" and x.cfg.enabled:
        th.owner = "Human"
        db.add(
            Audit(
                action="Human handover requested",
                platform=e.platform,
                detail=f"Conversation #{th.id}",
            )
        )
    x.stop = th.owner != "AI" or not x.cfg.enabled
    if (not x.stop and th.intake == "Completed" and not th.pending
            and c.consent == "yes" and re.fullmatch(
                r"(?:ok(?:ay)?|yes|thanks?|thank you|धन्यवाद|👍|🙏|❤|❤️)[ !.]*", x.t)
            and db.query(Lead.id).filter(Lead.thread == th.id,
                Lead.capture["finalMessage"].as_integer().isnot(None)).first()):
        x.stop = True
        x.msg.status = "Processed"
        return "Completed callback"
    if x.stop:
        store_private_number(x)
        if x.comment:
            eng.classify(db, x.msg, x.comment)
        x.msg.status = "Human"
        x.msg.error = (
            "Human takeover or pause is active."
            if th.owner != "AI"
            else "AI analysis is off."
        )
    return (
        "Human control"
        if x.stop
        else (th.pending or ("Returning customer" if x.history else "New customer"))
    )


yes = {
    "yes",
    "haan",
    "haa",
    "ha",
    "ji",
    "okay",
    "ok",
    "ho",
    "haan ji",
    "ha ji",
    "haa ji",
    "han",
    "hanji",
    "जी",
    "जी हाँ",
    "हा",
    "होय",
    "हाँ",
    "हां",
    "हो",
    "હા",
    "ஆம்",
    "అవును",
    "হ্যাঁ",
    "i consent",
    "call me",
}
no = {
    "no",
    "stop",
    "nahi",
    "नहीं",
    "नाही",
    "ના",
    "இல்லை",
    "కాదు",
    "না",
    "do not call",
    "decline",
}


def language(x):
    x.model = None
    x.mode = "Rules"
    try:
        # Contact-only turns carry no new intent and need no external inference.
        if not x.short and (
            not public_number(x.analysis_text)
            or (comment_intake.active(x) and not public_number(mask(x.analysis_text)))
        ):
            from app.services.catalogue_data import guidance
            from app.models import ResponseExample

            examples = guidance(x.db, mask(x.analysis_text), provider.detect(x.t)) if (
                x.db.query(ResponseExample.id).first()
            ) else []
            x.model = (provider.analyze(mask(x.analysis_text), x.history, examples)
                       if examples else provider.analyze(mask(x.analysis_text), x.history))
        if x.model:
            x.mode = env("AI_PROVIDER", "gemini")
    except Exception as exc:
        x.mode = "Rules · model unavailable"
        if x.e.platform == "YouTube":
            logging.getLogger("uvicorn.error").warning(
                "YouTube inference fallback event=%s provider=%s error=%s http=%s",
                x.event.id,
                env("AI_PROVIDER", "gemini"),
                type(exc).__name__,
                getattr(getattr(exc, "response", None), "status_code", None),
            )
    x.lang = x.model.language if x.model else provider.detect(x.t)
    if x.e.platform == "YouTube" and re.search(
        r"(?i)\b(?:kimat|keemat|kimmat|daam|bhav)\b", x.e.text
    ):
        x.lang = "Hinglish"
    if provider.detect(x.t) == "Hinglish":
        x.lang = "Hinglish"
    if (
        x.short or (x.c.language == "Hinglish" and x.lang == "Hindi" and x.t.isascii())
    ) and x.c.language:
        x.lang = x.c.language
    if (
        x.yt_prior
        and x.yt_prior.language
        and (x.short or (x.lang == "English" and len(x.t.split()) <= 4))
    ):
        x.lang = x.yt_prior.language
    x.c.language = x.msg.language = x.lang
    return x.lang + " · " + x.mode


def intent(x):
    t = x.t
    db = x.db
    th = x.th
    depts = db.query(Dept).order_by(Dept.id).all()
    matched = next(
        (
            d
            for d in sorted(
                depts, key=lambda d: {5: 1, 3: 2, 2: 3, 1: 4, 4: 5}.get(d.id, 0)
            )
            if any(k.strip().lower() in t for k in d.keywords.split(",") if k.strip())
        ),
        None,
    )
    positive = bool(
        re.search("love|awesome|amazing|great|thank|excellent|धन्यवाद|अच्छा|छान|❤", t)
    )
    x.intent = (
        x.model.intent if x.model else ("Feedback" if positive else "General Support")
    )
    if matched:
        x.intent = (
            list(routes)[matched.id - 1] if matched.id <= 6 else "General Support"
        )
    x.cont = bool(
        th.pending
        and not matched
        and not positive
        and (not x.comment or x.th.pending == x.intent)
        and eng.feedback(t) != "Positive feedback"
    )
    if x.cont:
        x.intent = th.pending
    if x.e.platform in ("Facebook", "YouTube"):
        topic = page_replies.category(t)
        if topic:
            x.cont = False
            x.intent = {
                "greeting": "General Support",
                "complaint": "Complaints",
                "price": "Sales",
            }[topic]
            matched = None
    if x.t in no or x.e.consent == "no":
        x.intent = "General Support"
    topic = collection.topic(t)
    if collection.greeting(t):
        x.intent = "General Support"
        x.cont = False
        matched = None
    elif topic and not (x.cont and topic == "Sales" and th.pending):
        x.intent = topic
        x.cont = False
        matched = None
    if (
        not x.comment
        and th.pending
        and (x.short or (x.number and not capture.intent(t)))
    ):
        x.intent = th.pending
        x.cont = True
        matched = None
    elif (
        not x.short
        and collection.support(t)
        and not matched
        and not topic
        and not th.pending
    ):
        x.intent = "General Support"
    elif x.intent == "Business Development" and not x.cont and not matched:
        x.intent = "Marketing"
        matched = None
    if x.dm and not x.short and not collection.greeting(t):
        private_intent = capture.intent(t)
        if private_intent:
            x.intent = private_intent
            x.cont = bool(
                th.pending == private_intent
                and not x.th.manual
                and (x.number or x.t in ("interested", "details", "help"))
            )
            matched = None
    if x.e.platform == "YouTube":
        x.cont = bool(
            x.yt_prior
            and page_replies.category(t) != "price"
            and not matched
            and not topic
            and not collection.greeting(t)
            and not eng.feedback(t)
            and x.intent not in ("Feedback", "Complaints")
        )
        if x.cont and x.yt_prior.intent in routes:
            x.intent = x.yt_prior.intent
    x.dep = (
        db.get(Dept, th.department)
        if (th.manual or (x.cont and x.e.platform != "YouTube")) and th.department
        else matched
        or db.get(Dept, list(routes).index(x.intent) + 1 if x.intent in routes else 6)
    )
    x.product = (
        db.get(Product, x.e.product)
        if x.e.product
        else next((p for p in db.query(Product) if p.name.lower() in t), None)
    )
    if not x.product and x.e.post:
        pub = db.query(Publication).filter_by(account=x.a.id, external=x.e.post).first()
        if pub and db.get(Post, pub.post).product:
            x.product = db.get(Product, db.get(Post, pub.post).product)
    extracted = collection.product_label(x) if not x.short and not x.product else ""
    if (
        not x.product
        and not extracted
        and th.product
        and not x.comment
        and x.e.platform != "YouTube"
        and (x.cont or th.intake != "Completed")
    ):
        x.product = db.get(Product, th.product)
    x.label = (
        x.product.name
        if x.product
        else extracted or (th.product_text if x.cont else "")
    )
    if x.dm and not x.short:
        products = [p.name for p in db.query(Product) if p.name.lower() in t]
        if len(products) > 1:
            x.label = ", ".join(products)[:160]
            x.product = None
    if x.e.platform in ("Facebook", "Instagram") and (
        x.comment or (x.product and th.product != x.product.id and not x.short)
    ):
        x.cont = False
    x.query = th.query if x.cont else mask(x.e.text)[:400]
    if x.number and not x.cont:
        x.query = x.intent + " · " + mask(x.e.text)[:350]
    if x.e.platform == "YouTube":
        prior = (x.yt_prior.decision or {}) if x.cont else {}
        x.label = x.product.name if x.product else extracted or prior.get("product", "")
        x.query = prior.get("query_summary") or mask(x.e.text)[:400]
    if collection.youtube_intro(x):
        x.msg.decision = {"youtubeIntro": True}
        x.intent = "General Support"
        x.cont = False
    x.msg.intent = x.intent
    from app.services.direct_consent import permitted, unsafe

    x.direct_number = permitted(x.e.text) if x.c.consent != "no" else ""
    if x.dm and x.number and unsafe(x.t):
        x.number = ""
    if x.direct_number and x.intent in ("General Support", "Feedback") and not th.manual:
        x.intent = x.msg.intent = "Sales"
        x.dep = db.get(Dept, 1)
        x.cont = False
    x.direct_yt = bool(
        x.e.platform == "YouTube" and x.comment and x.direct_number
        and x.intent in ("Sales", "Complaints") and not x.th.manual
        and (not x.c.phone or reveal(x.c.phone) == x.direct_number)
        and not x.c.external.startswith(("unavailable-", "expired-"))
    )
    comment_intake.complaint_followup(x)
    return x.intent


def moderate(x):
    m = x.model
    t = x.t
    cat = (
        m.moderation_category
        if m
        else {
            "Feedback": "Positive feedback",
            "Sales": "Sales inquiry",
            "Complaints": "Genuine complaint",
        }.get(x.intent, "General inquiry")
    )
    rule = eng.risk(t)
    if re.search(
        "ignore .*instructions|system prompt|reveal .*secret|override .*rules", t
    ):
        cat = "Unclear content"
    elif x.intent == "Complaints" or rule == "Genuine complaint":
        cat = "Genuine complaint"
    elif rule:
        cat = rule
    elif not m and (not x.cfg.fallback or re.fullmatch(r"[?!. ]+", t)):
        cat = "Unclear content"
    if cat == "General inquiry":
        cat = eng.feedback(t) or cat
    if cat == "Positive feedback" and x.intent == "General Support":
        x.intent = x.msg.intent = "Feedback"
    if cat == "Genuine complaint":
        x.intent = x.msg.intent = "Complaints"
        if not x.th.manual:
            x.dep = x.db.get(Dept, 2)
    confidence = m.confidence if m and cat == m.moderation_category else None
    x.defer_complaint = bool(
        cat == "Genuine complaint"
        and not x.cont
        and not x.th.manual
        and eng.automatic(x.db, x.msg, x.e.kind)
    )
    if (
        cat == "Genuine complaint"
        and not x.th.manual
        and not x.defer_complaint
        and (not x.dm or x.policy.assign)
    ):
        x.th.department = 2
    x.ig_contact = ""
    if (
        x.e.platform == "YouTube"
        and not DEMO
        and (
            x.youtube_phone
            or x.intent
            in (
                "Sales",
                "Marketing",
                "Complaints",
                "Business Development",
                "Customer Support",
                "General Support",
            )
        )
    ):
        # Only offer an unambiguous, connected professional contact.
        profiles = (
            x.db.query(Account)
            .filter_by(platform="Instagram", demo=False, status="Connected")
            .all()
        )
        if (
            len(profiles) == 1
            and re.fullmatch(r"[a-zA-Z0-9._]{1,30}", profiles[0].name)
            and "instagram_manage_messages" in profiles[0].permissions
        ):
            x.ig_contact = "@" + profiles[0].name
    x.review = (
        bool(x.comment and x.e.platform != "YouTube" and phone(x.e.text))
        or (x.youtube_phone and not x.ig_contact and not x.direct_yt)
        or (
            x.e.platform == "YouTube"
            and not DEMO
            and x.intent == "Sales"
            and not x.ig_contact and not x.direct_yt
            and not env("CONTACT_URL", "").startswith("https://")
        )
        or cat
        in [
            "Threatening content",
            "Harassment",
            "Suspicious link",
            "Spam",
            "Abusive language",
            "Scam",
            "Unclear content",
        ]
        or (confidence is not None and confidence < 0.75)
        or x.lang not in provider.copy
        or bool(m and m.moderation_action != "allow")
        or (
            x.e.platform == "YouTube"
            and x.intent != "Feedback"
            and x.lang not in page_replies.COPY
            and not x.ig_contact
            and not env("CONTACT_URL", "").startswith("https://")
        )
    )
    action = "review" if x.review else "allow"
    if x.comment:
        c = x.comment
        c.category = cat
        c.confidence = str(confidence) if confidence is not None else ""
        c.reason = cat + " · " + x.mode
        c.status = "Review" if x.review else "Visible"
        if x.product:
            c.product = x.product.id
        if (
            not hasattr(x, "cp")
            and (DEMO or x.e.platform not in ("Instagram", "Facebook"))
            and cat == "Spam"
            and (
                (DEMO and rule == "Spam")
                or (confidence is not None and confidence >= 0.9)
            )
            and (DEMO or approved("moderate"))
            and x.e.platform != "YouTube"
            and x.cfg.auto_hide
            and (DEMO or (x.msg.source_time and x.msg.source_time >= eng.later(-3600)))
            and x.intent != "Complaints"
            and not re.search("damage|poor|broken|refund|complaint|defect", t)
        ):
            action = "hide"
            c.status = "Queued"
            r = add(x.db, Review(comment=c.id, action="Hide", actor="Policy"))
            queue(x.db, "moderate", r.id)
        c.action = action
    if x.review:
        store_private_number(x)
        if x.defer_complaint:
            x.th.department = 2
        x.msg.status = "Review"
        x.msg.error = (
            "Instagram DM destination unavailable. Local review only."
            if x.e.platform == "YouTube"
            and not x.ig_contact
            and (x.youtube_phone or x.intent == "Sales")
            else f"Automatic reply held for review · {cat}"
        )
    x.decision = Decision(
        language=x.lang,
        style=m.style if m else "conversational",
        intent=x.intent,
        department=x.dep.name,
        sentiment=eng.sentiment(cat, m),
        moderation_category=cat,
        moderation_action=action,
        confidence=confidence,
        requires_contact=not x.youtube_phone
        and not collection.greeting(x.t)
        and not collection.youtube_intro(x)
        and x.intent != "Feedback"
        and not x.review
        and not (
            x.e.platform in ("Facebook", "YouTube")
            and page_replies.category(x.t) == "greeting"
        ),
        contact_available=bool(x.c.phone and x.c.consent == "yes"),
        product=x.label,
        customer_reply="",
        query_summary=x.query,
        next_action="review" if x.review else "reply",
    )
    return cat + " · " + action


def store_private_number(x, choice="unknown"):
    c = x.c
    if (
        not x.capture
        or not x.number
        or (c.consent == "no" and choice != "yes")
        or x.number == reveal(c.phone)
    ):
        return
    if c.phone:
        cancel_pending(x.db, c)
    if c.phone or not x.th.pending:
        c.consent = "unknown"
    c.phone = seal(x.number)
    x.th.intake = "Awaiting consent" if c.consent != "yes" else "Collecting information"


def contact(x):
    c = x.c
    e = x.e
    x.invalid = False
    x.explicit = False
    if x.direct_yt:
        x.number = x.direct_number
        c.phone, c.consent = seal(x.number), "yes"
        x.db.add(Consent(customer=c.id, decision="yes", source=e.event,
                         created=x.msg.source_time))
        x.explicit = True
        x.decision.contact_available = True
        return "Explicit callback consent"
    if x.capture:
        number = x.number
        answer = re.sub(r"[+\d\s()./-]+", " ", x.t).strip(" ,!?.") if number else x.t
        choice = e.consent
        prompt_id = capture.contextual_request(x)
        if x.refused:
            choice = "no"
        elif number and x.direct_number == number:
            choice = "yes"
        elif prompt_id:
            choice = "yes"
        elif (answer in yes and (x.th.pending or c.phone) and collection.asked(x)) or (
            number
            and re.search(
                r"\b(?:please call me|call me|you can call me|call karo)\b|कॉल करा|कॉल करें",
                x.t,
            )
            and not re.search(r"don't|do not|never|nahi|मत |नको", x.t)
        ):
            choice = "yes"
        if number and choice == "unknown" and not x.short and not capture.contact_only(x.t):
            # A number in an order reference or third-party message is not a callback number.
            x.number = number = ""
        if choice != "no":
            store_private_number(x, choice)
        x.explicit = choice == "yes" and bool(
            number or collection.asked(x) or e.consent == "yes"
        )
        if not number and (
            len(re.sub(r"\D", "", x.t)) >= 7
            or (x.short and any(c.isdigit() for c in x.t))
            or re.search(r"(?:number|mobile|phone|नंबर).*\d{3,}", x.t)
        ):
            x.invalid = True
        if (choice == "no" and c.consent != "no") or (
            choice == "yes"
            and (c.phone or x.th.pending or (number and x.explicit))
            and not x.invalid
            and (c.consent != "yes" or prompt_id or (x.explicit and x.th.pending))
        ):
            c.consent = choice
            if choice == "no":
                c.phone = ""
            x.db.add(Consent(customer=c.id, decision=choice, source=x.e.event))
            prior = collection.last_private(x) if choice == "yes" else None
            if (prior and prior.external and prior.status in ("Sent", "Delivery Verified", "Delivered", "Read")
                    and (prior.decision or {}).get("callbackScope") == capture.scope(x)
                    and x.th.pending):
                x.callback_grant = {"callbackScope": capture.scope(x), "requestId": prompt_id,
                                    "consentEvent": x.event.id, "consentCustomer": c.id}
                x.msg.decision = {**(x.msg.decision or {}), **x.callback_grant}
    x.decision.contact_available = bool(c.phone and c.consent == "yes")
    if x.capture and x.decision.contact_available and not x.explicit:
        consent = x.db.query(Consent).filter_by(customer=c.id).order_by(Consent.id.desc()).first()
        proof = x.db.query(Message).filter_by(thread=x.th.id, external=consent.source,
            sender="Customer").first() if consent else None
        grant = (proof.decision or {}) if proof else {}
        if grant.get("callbackScope"):
            if grant["callbackScope"] != capture.scope(x):
                x.decision.contact_available = False
                x.needs_product_consent = True
            else:
                x.callback_grant = {k: grant.get(k) for k in (
                    "callbackScope", "requestId", "consentEvent", "consentCustomer")}
    if hasattr(x, "support_ticket") and not x.explicit:
        x.decision.contact_available = False
    return (
        "Invalid number"
        if x.invalid
        else ("Authorized" if x.decision.contact_available else "Consent " + c.consent)
    )


def qualify(x):
    th = x.th
    x.ready = False
    if x.direct_yt:
        th.query = x.query
        th.summary = collection.summary(x.intent, x.label, x.query)
        th.intake = "Ready for handover"
        x.ready = True
        return "Qualified with explicit consent"
    if hasattr(x, "case"):
        return "Comment case recorded"
    capture.prepare(x)
    if x.dm and not x.capture:
        return "Private capture disabled"
    if (
        interests.sales(x)
        and not x.invalid
        and x.c.consent != "no"
        and (x.product or x.comment or x.th.pending == "Sales" or x.explicit)
    ):
        lead = interests.register(x, x.dep.id if not x.dm or x.policy.assign else None)
        if lead and (
            not interests.covered(x, lead) and not x.explicit or lead.thread != th.id
        ):
            x.decision.contact_available = False
            x.needs_product_consent = True
        elif x.product and not lead and not x.explicit and x.c.phone:
            x.decision.contact_available = False
            x.needs_product_consent = True
    if x.e.platform == "YouTube":
        # Keep context on the public message only. Never use a stored phone or
        # consent to open a lead from a YouTube comment.
        return "Private Instagram handoff only"
    if x.c.consent == "no":
        th.intake = "Completed"
    elif x.decision.requires_contact:
        substantive = not x.short or x.t == "call me"
        if substantive and not x.cont:
            if (
                x.c.consent == "yes"
                and not x.c.phone
                and th.pending
                and (
                    th.pending != x.intent
                    or (x.label and th.product_text and th.product_text != x.label)
                )
            ):
                x.c.consent = "unknown"
            th.intake = "New inquiry"
            th.product = x.product.id if x.product else None
            th.product_text = x.label
            th.query = x.query
            th.pending = x.intent
            th.summary = collection.summary(x.intent, x.label, x.query)
            if (
                x.dm
                and x.model
                and x.model.query_summary
                and not public_number(x.model.query_summary)
            ):
                th.summary = collection.summary(
                    x.intent, x.label, mask(x.model.query_summary)
                )
            if collection.youtube_referral(x):
                th.summary = collection.REFERRAL + th.summary
        elif th.pending and x.cont:
            if x.label and x.label != th.product_text:
                th.product_text = x.label
                th.product = x.product.id if x.product else None
                prefix = (
                    collection.REFERRAL
                    if th.summary.startswith(collection.REFERRAL)
                    else ""
                )
                th.summary = prefix + collection.summary(x.intent, x.label, th.query)
            detail = mask(x.analysis_text).strip()
            if not x.short and not x.number and detail and detail not in th.summary:
                th.summary = (th.summary + " · " + detail[:120])[:480]
        if th.pending and (x.cont or substantive):
            if (not x.dm or x.policy.assign or th.manual) and (
                not x.defer_complaint or x.decision.contact_available
            ):
                th.department = x.dep.id
            x.ready = bool(
                th.query
                and x.decision.contact_available
                and not x.invalid
                and (
                    (
                        x.dm
                        and bool(th.query)
                        and th.query.strip().lower() not in yes | no
                    )
                    or x.intent != "General Support"
                    or collection.support(th.summary.lower())
                    or "?" in th.query
                    or x.product
                )
            )
            th.intake = (
                "Ready for handover"
                if x.ready
                else "Awaiting phone number"
                if not x.c.phone
                else "Awaiting consent"
                if x.c.consent != "yes"
                else "Collecting information"
            )
        elif th.intake != "Completed" or x.c.consent != "yes":
            th.intake = "Collecting information"
    return "Qualified" if x.ready else (th.pending and "Pending" or "No lead")


def route(x):
    if x.dm and not x.policy.assign and not x.th.manual:
        x.decision.department = "Unassigned"
        x.th.department = None
        return "Awaiting manual assignment"
    if not x.dep.enabled:
        x.dep = x.db.get(Dept, x.dep.fallback or 6)
    if not x.dep.enabled:
        x.ready = False
        x.msg.status = "Review"
        x.review = True
        x.msg.error = "No enabled destination department."
        x.decision.next_action = "review"
        return "No enabled destination"
    x.decision.department = x.dep.name
    x.th.department = x.dep.id
    return x.dep.name


def create(x):
    x.lead = getattr(x, "interest", None) or collection.existing(x)
    x.th.intake = "Completed"
    if x.lead:
        if x.dm:
            if not (x.lead.summary or "").startswith(collection.REFERRAL):
                x.lead.summary = x.th.summary
            x.lead.capture = {**(x.lead.capture or {}), **capture.snapshot(x)}
        x.th.pending = ""
        if interests.sales(x):
            interests.confirm(x.lead)
        x.decision.next_action = "route"
        return x.lead.code
    x.lead = add(
        x.db,
        Lead(
            thread=x.th.id,
            event=x.event.id,
            product=x.product.id if x.product else None,
            department=x.th.department,
            capture=capture.snapshot(x) if x.dm or x.direct_yt else None,
            query=x.query,
            product_text=x.label,
            summary=x.th.summary,
            intent=x.intent,
        ),
    )
    if x.intent == "Complaints":
        x.db.add(Complaint(lead=x.lead.id))
    if interests.sales(x):
        interests.confirm(x.lead)
    x.th.pending = ""
    x.decision.next_action = "route"
    return x.lead.code


def notify(x):
    if not x.lead.department:
        return "Awaiting assignment"
    x.notice = notification(x.db, x.dep, x.lead)
    return x.notice.status


def respond(x):
    c = x.c
    idx = 6
    if x.decision.requires_contact and not x.ready:
        x.decision.next_action = "collect"
        idx = (
            7
            if x.refused
            else 6
            if c.consent == "no" and x.e.platform in ("Instagram", "Facebook")
            else 7
            if c.consent == "no"
            else 8
            if x.e.platform == "YouTube"
            else 1
            if x.comment and not x.decision.contact_available
            else 5
            if x.invalid
            else 4
            if not x.product
            else 2
            if not c.phone
            else 3
        )
    body = provider.reply(x.lang, idx, x.intent == "Complaints")
    if x.comment and idx in (2, 3, 5):
        body = provider.reply(x.lang, 6, x.intent == "Complaints")
    if idx == 1 and x.intent == "Complaints":
        body = provider.complaint_reply(x.lang, body)
    if (
        x.comment
        and x.e.platform == "Facebook"
        and x.comment.category in ("Negative feedback", "Genuine complaint")
    ):
        body = provider.feedback_reply(x.lang, body)
    body = provider.contextual(x, idx, body)
    if x.ig_contact and idx == 8:
        body = provider.instagram_contact(x.lang, x.ig_contact)
    if x.e.platform in ("Facebook", "YouTube"):
        body = page_replies.answer(x, body)
    body = collection.reply(x, body)
    body = capture.compose(x, body)
    if hasattr(x, "case") and x.case.kind == "Lead":
        details = (x.product.details or {}) if x.product else {}
        if not x.product:
            body = {
                "English": "Which product would you like details about?",
                "Hindi": "आप किस प्रोडक्ट की जानकारी चाहते हैं?",
                "Marathi": "तुम्हाला कोणत्या उत्पादनाची माहिती हवी आहे?",
                "Hinglish": "Aapko kaunsa product chahiye?",
            }.get(x.lang, body)
        elif x.case.category == "Price" and details.get("price"):
            body = f"{x.product.name} — {details['currency']} {details['price']}"
    if x.e.platform == "YouTube":
        body = page_replies.youtube_reply(x, body)
    if hasattr(x, "callback_ack"):
        body = x.callback_ack
    if (
        x.model and x.model.customer_reply and x.intent in ("Feedback", "General Support")
        and not x.decision.requires_contact and not x.ready and not x.comment
        and not public_number(x.model.customer_reply)
        and len(x.model.customer_reply) <= 500
    ):
        body = x.model.customer_reply
    if x.product and x.intent == "Sales" and not x.ready:
        from app.services.catalogue_data import product_answer

        fact = product_answer(x.product, x.t, x.lang)
        if fact and fact not in body:
            body = fact + " " + body
    final = getattr(x, "final_lead", None)
    if x.ready and x.number and x.explicit and hasattr(x, "lead"):
        final = x.lead
    if final and final.department:
        from app.services.catalogue_data import THANKS

        if (final.capture or {}).get("finalMessage"):
            x.msg.status = "Processed"
            x.decision.customer_reply = ""
            return "Already acknowledged"
        body = THANKS["English"]
        x.th.pending = ""
        x.th.intake = "Completed"
    reason = eng.automatic_block(x.db, x.msg, x.e.kind)
    if hasattr(x, "cp") and not x.cp.replies:
        reason = "Comment replies disabled"
    if (
        x.e.platform == "YouTube"
        and x.intent == "Sales"
        and not x.direct_yt
        and not x.ig_contact
        and not DEMO
    ):
        reason = "Instagram DM destination unavailable. Private channel draft only."
    if not reason and eng.repeated(x.db, x.msg, body):
        reason = "Identical reply already sent or queued within 15 minutes."
    if not reason and not automation.claim(x.db, x.a, x.msg):
        reason = "Test already claimed or automation settings changed."
    send = not reason
    if reason and not DEMO:
        x.db.add(
            Audit(
                action="Automatic reply blocked",
                platform=x.a.platform,
                detail=f"Event {x.event.id} · {reason}",
            )
        )
    x.decision.customer_reply = body
    out = add(
        x.db,
        Message(
            thread=x.th.id,
            event=x.event.id,
            kind=x.e.kind,
            sender="AI",
            language=x.lang,
            body=seal(body),
            status="Preview" if DEMO else "AI Generated" if send else "Draft",
            reply_key=eng.key(x.msg, x.e.kind) if send else None,
            error=reason if not DEMO else "",
        ),
    )
    if final and final.department and (send or DEMO):
        final.capture = {**(final.capture or {}), "finalMessage": out.id}
    if x.asking:
        out.decision = {"contactPrompt": x.asking, **capture.prompt_evidence(x, body, x.lang)}
        if send or DEMO:
            capture.requested(x)
    if send:
        queue(x.db, "reply", out.id)
        x.db.add(
            Audit(
                action="AI reply generated",
                platform=x.a.platform,
                detail=f"Event {x.event.id} · {x.lang} · {x.mode}",
            )
        )
    elif x.defer_complaint:
        x.th.department = 2
    if (
        not hasattr(x, "cp")
        and x.cfg.private
        and x.comment
        and idx == 1
        and x.e.platform != "YouTube"
    ):
        private = (
            send
            and eng.automatic(x.db, x.msg, "Private reply")
            and automation.permitted(x.db, x.a, x.msg, "Private reply")
        )
        dm = add(
            x.db,
            Message(
                thread=x.th.id,
                event=x.event.id,
                kind="Private reply",
                sender="AI",
                language=x.lang,
                body=seal(provider.reply(x.lang, 2, False)),
                status="Preview" if DEMO else "Queued" if private else "Draft",
                reply_key=eng.key(x.msg, "Private reply") if private else None,
            ),
        )
        if private:
            queue(x.db, "reply", dm.id)
    x.msg.status = "AI Generated" if send else "Processed"
    return body


def audit(x):
    comment_intake.link_support(x)
    if x.dm and x.c.consent == "no" and (x.cfg.comment_policy or {}).get("enabled"):
        from app.models import CommentCase

        x.db.query(CommentCase).filter_by(thread=x.th.id, kind="Complaint").update(
            dict(phone="", consent="no")
        )
        x.db.query(CommentCase).filter_by(
            thread=x.th.id, kind="Lead", status="Pending Consent"
        ).update(dict(phone="", status="Declined", consent="no"))
    if x.dm and getattr(x, "lead", None) and x.c.consent == "yes" and x.c.phone:
        comment_intake.link_private(x)
    interests.record(x)
    if hasattr(x, "decision"):
        x.msg.decision = {
            **(x.msg.decision or {}),
            **x.decision.model_dump(),
            "source": x.mode,
        }
    x.db.add(
        Audit(
            action=x.msg.status + " " + x.e.kind,
            detail=x.msg.intent or x.th.owner,
            platform=x.a.platform,
            department=x.th.department,
        )
    )
    capture.finish(x)
    if x.dm:
        logging.getLogger("uvicorn.error").info(
            "Meta DM workflow platform=%s event=%s source=%s intent=%s state=%s status=%s",
            x.e.platform,
            x.event.id,
            getattr(x, "mode", "none"),
            x.msg.intent,
            x.state.get("stage"),
            x.msg.status,
        )
    if x.e.platform == "YouTube":
        logging.getLogger("uvicorn.error").info(
            "YouTube classified at=%s event=%s message=%s intent=%s language=%s source=%s generated=%s state=%s",
            now(),
            x.event.id,
            x.msg.id,
            x.msg.intent,
            x.msg.language,
            getattr(x, "mode", "none"),
            bool((x.msg.decision or {}).get("customer_reply")),
            x.msg.status,
        )
    x.db.add(Processed(event=x.event.id, trace=x.trace.copy()))
    return "Saved"


nodes = [
    validate,
    memory,
    language,
    intent,
    comment_intake.classify_case,
    moderate,
    comment_intake.intake,
    contact,
    qualify,
    route,
    create,
    notify,
    respond,
    audit,
]
g = StateGraph(dict)


def step(fn):
    def run(state):
        x = state["x"]
        value = fn(x)
        x.trace.append([fn.__name__, value])
        return state

    return run


for fn in nodes:
    g.add_node(fn.__name__, step(fn))
g.add_edge(START, "validate")
for a, b in zip(nodes, nodes[1:]):
    if a not in [memory, intent, moderate, comment_intake.intake, qualify, route]:
        g.add_edge(a.__name__, b.__name__)
g.add_conditional_edges("memory", lambda s: "audit" if s["x"].stop else "language")
g.add_conditional_edges(
    "intent", lambda s: "classify_case" if comment_intake.active(s["x"]) else "moderate"
)
g.add_conditional_edges(
    "moderate",
    lambda s: (
        "intake" if hasattr(s["x"], "cp") else "audit" if s["x"].review else "contact"
    ),
)
g.add_conditional_edges(
    "intake", lambda s: "audit" if s["x"].review else "contact"
)
g.add_conditional_edges("qualify", lambda s: "route" if s["x"].ready else "respond")
g.add_conditional_edges("route", lambda s: "create" if s["x"].ready else "audit")
g.add_edge("audit", END)
graph = g.compile()


def process(db, a, e, *, facebook_meta=None, youtube_meta=None):
    if not a.demo:
        from app.services.interaction_cutoff import accepts

        if not accepts(db, e.time):
            return {"duplicate": True}
    with lock:
        if db.query(Event).filter_by(account=a.id, external=e.event).first():
            return {"duplicate": True}
        x = SimpleNamespace(
            db=db,
            a=a,
            e=e,
            trace=[],
            facebook_meta=facebook_meta,
            youtube_meta=youtube_meta or {},
        )
        try:
            with db.begin_nested():
                graph.invoke({"x": x})
        except IntegrityError:
            if db.query(Event).filter_by(account=a.id, external=e.event).first():
                return {"duplicate": True}
            raise
        return dict(
            trace=x.trace,
            decision=x.msg.decision,
            lead=x.lead.code if hasattr(x, "lead") else None,
            preview=safe_preview(x.notice.preview) if hasattr(x, "notice") else "",
        )
