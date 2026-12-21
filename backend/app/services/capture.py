"""Private intake. Never join platform identities or put contact details in state."""

import re
from app.schemas import CapturePolicy
from app.models import Message, Consent
from app.services.security import mask, public_number
from app.services import collection
from app.core.config import reveal
from app.agents import provider


def allowed(cfg, platform):
    p = CapturePolicy(**(cfg.capture or {}))
    return p.enabled and {"Instagram": p.instagram, "Facebook": p.messenger}.get(
        platform, False
    )


def stage(x, name):
    if not x.dm:
        return
    x.state["stage"] = name
    if not x.steps or x.steps[-1] != name:
        x.steps.append(name)


def begin(x):
    x.dm = x.e.kind == "DM" and x.e.platform in ("Instagram", "Facebook")
    x.policy = CapturePolicy(**(x.cfg.capture or {}))
    x.capture = x.dm and allowed(x.cfg, x.e.platform)
    x.state = dict(x.th.capture or {})
    x.steps = []
    x.asking = False
    if not x.dm:
        return
    if not x.state:
        stage(x, "NEW_CUSTOMER")
    prior = (
        x.db.query(Message)
        .filter_by(thread=x.th.id, kind="DM", sender="Customer")
        .order_by(Message.id.desc())
        .limit(5)
    )
    x.history = [
        dict(
            intent=m.intent,
            language=m.language,
            query="[private]"
            if public_number(reveal(m.body))
            else mask(reveal(m.body))[:160],
        )
        for m in reversed(prior.all())
    ]
    x.greeted = bool(
        x.history and collection.greeting(x.history[-1]["query"].lower().strip(" .!?"))
    )
    x.transfer = bool(
        x.policy.handover
        and re.search(
            r"\b(?:human agent|real person|talk to (?:a |an )?(?:human|agent|manager)|speak to (?:an? )?(?:agent|manager)|agent se baat|human please)\b|इंसान से बात|प्रतिनिधीशी बोला",
            x.t,
        )
    )


def contact_only(t):
    rest = re.sub(r"[\d\s+()./-]", "", t)
    return rest in {
        "mynumberis",
        "myphonenumberis",
        "mynumber",
        "mymobilenumberis",
        "myphone",
        "meranumber",
        "meranumberhai",
        "मेरानंबरहै",
        "माझानंबर",
        "माझानंबरआहे",
        "मोबाइलनंबर",
        "number",
        "phone",
        "mobile",
    }


def normalize(t):
    for pattern, replacement in [
        (r"\b(?:hii+|helo+|helloo+|heyy+|hlo)\b", "hello"),
        (r"\b(?:ptrice|prcie|prce|pirce|pric|prc|prizee)\b", "price"),
        (r"\b(?:intrsted|intersted|intrested|intrest)\b", "interested"),
        (r"\b(?:detals|detils|deatils|dtls)\b", "details"),
        (r"\b(?:hlp|halp)\b", "help"),
    ]:
        t = re.sub(pattern, replacement, t)
    return t


def intent(t):
    if re.search(
        r"damag|defect|broken|complain|bad (?:product|experience|service)|poor (?:quality|service)|not working|kaam nahi|kharab|खराब|तुट|खरेदी.*समस्या|शिकायत|तक्रार|काम करत नाही",
        t,
    ):
        return "Complaints"
    if re.search(
        r"\b(?:install\w*|warr?ant[yi]|delivery|deliver|returns?|refund|technical|tech support|repair|tracking|urgent|setup|replace\w*)\b|वारंटी|वॉरंटी|डिलीवरी|डिलिव्हरी|इंस्टॉलेशन|परतावा|तांत्रिक",
        t,
    ):
        return "Customer Support"
    if re.search(
        r"partner|collab|promotion|influencer|advertis|साझेदारी|भागीदारी|प्रचार", t
    ):
        return "Marketing"
    if re.search(
        r"\b(?:price|pricing|details?|interested|offers?|discount|dealer(?:ship)?|quotation|quote|buy|purchase|order now|stock|available|availability|cost|rate|how much|kitn[aei]|k[ie]+mat|chahiye)\b|कीमत|किंमत|भाव|खरीद|खरेदी|चाहिए|पाहिजे|डीलर|जानकारी|माहिती|ऑफर",
        t,
    ):
        return "Sales"


def prepare(x):
    if not x.dm:
        return
    if x.c.consent == "no":
        stage(x, "CONTACT_DECLINED")
        return
    if not x.capture or x.transfer:
        x.decision.requires_contact = False
        return
    if not x.decision.requires_contact:
        return
    if not x.short and not x.cont:
        if x.state.get("stage") in ("DEPARTMENT_ASSIGNED", "LEAD_CREATED") or (
            x.th.pending and x.th.pending != x.intent
        ):
            x.state = {}
        stage(x, "INTENT_DETECTED")
    if (
        x.c.consent == "yes"
        and x.c.phone
        and not collection.private_number(reveal(x.c.phone))
    ):
        x.decision.contact_available = False
    if not x.policy.recognition:
        if x.number:
            x.state["freshPhone"] = True
        if not x.state.get("freshPhone"):
            x.decision.contact_available = False
    if x.decision.contact_available:
        stage(x, "CONTACT_VALIDATED")


def snapshot(x):
    consent = (
        x.db.query(Consent)
        .filter_by(customer=x.c.id, decision="yes")
        .order_by(Consent.id.desc())
        .first()
    )
    return {
        "language": x.lang,
        "consentAt": consent.created if consent else None,
        "consent": x.c.consent,
    }


def finish(x):
    if not x.dm:
        return
    if x.th.owner != "AI":
        stage(x, "HUMAN_HANDOVER")
    elif x.c.consent == "no":
        stage(x, "CONTACT_DECLINED")
    elif getattr(x, "lead", None):
        stage(x, "LEAD_CREATED")
        if x.lead.department:
            stage(x, "DEPARTMENT_ASSIGNED")
        x.state = {"stage": x.state["stage"]}
    x.th.capture = dict(x.state)
    if x.stop:
        return
    x.msg.decision = {
        **(x.msg.decision or {}),
        "captureStage": x.state.get("stage"),
        "captureSteps": x.steps,
    }


COPY = {
    "Sales": (
        "I can help with your product enquiry.",
        "मैं उत्पाद की जानकारी में मदद कर सकता हूँ।",
        "उत्पादनाच्या चौकशीसाठी आम्ही मदत करू.",
        "Product ki enquiry mein hum help kar sakte hain.",
    ),
    "Complaints": (
        "I’m sorry about your experience.",
        "आपको हुई परेशानी के लिए खेद है।",
        "झालेल्या त्रासाबद्दल क्षमस्व.",
        "Pareshani ke liye sorry.",
    ),
    "Customer Support": (
        "I can help with support.",
        "मैं आपकी मदद कर सकता हूँ।",
        "आम्ही तुम्हाला मदत करू.",
        "Support mein hum help karenge.",
    ),
    "Marketing": (
        "Thanks for reaching out about working together.",
        "सहयोग के लिए संपर्क करने पर धन्यवाद।",
        "सहकार्यासाठी संपर्क केल्याबद्दल धन्यवाद.",
        "Collaboration ke liye shukriya!",
    ),
    "General Support": (
        "Happy to help.",
        "ज़रूर, हम मदद करेंगे।",
        "नक्की, आम्ही मदत करू.",
        "Bilkul, hum help karenge.",
    ),
    "chat": (
        "We can continue here without a call.",
        "हम बिना कॉल के यहीं बात कर सकते हैं।",
        "कॉल न करता इथेच बोलूया.",
        "Bina call ke yahin chat kar sakte hain.",
    ),
    "model": (
        "Which product or model is this about?",
        "किस उत्पाद या मॉडल की बात है?",
        "कोणत्या उत्पादनाबद्दल किंवा मॉडेलबद्दल विचारत आहात?",
        "Kaunsa product ya model hai?",
    ),
    "issue": (
        "What happened, and what help do you need?",
        "क्या हुआ और आपको कैसी मदद चाहिए?",
        "काय झाले आणि तुम्हाला काय मदत हवी आहे?",
        "Kya hua aur kaise help kar sakte hain?",
    ),
    "quantity": (
        "How many units do you need?",
        "कितने पीस चाहिए?",
        "किती नग हवे आहेत?",
        "Kitne pieces chahiye?",
    ),
    "city": (
        "Which city is this for?",
        "किस शहर के लिए?",
        "कोणत्या शहरासाठी?",
        "Kis city ke liye?",
    ),
    "more": (
        "What would you like to know?",
        "आप क्या जानना चाहते हैं?",
        "तुम्हाला काय जाणून घ्यायचे आहे?",
        "Aap kya jaanna chahte hain?",
    ),
    "retry": (
        "A callback is optional.",
        "कॉल लेना आपकी इच्छा है।",
        "कॉल घेणे ऐच्छिक आहे.",
        "Callback optional hai.",
    ),
    "consent": (
        "May our team call you about this? Reply yes or no.",
        "क्या हम आपको कॉल कर सकते हैं? हाँ या नहीं लिखें।",
        "आम्ही कॉल करू शकतो का? हो किंवा नाही लिहा.",
        "Kya team aapko call kar sakti hai? Haan ya nahi likhiye.",
    ),
}


def compose(x, default):
    if not x.dm or collection.youtube_intro(x):
        return default
    if x.lang not in collection.LANGS:
        if x.ready or x.intent == "Feedback":
            return default
        if x.c.consent == "no":
            return provider.reply(x.lang, 7, False)
        if not x.capture or collection.greeting(x.t) or not x.decision.requires_contact:
            return provider.reply(x.lang, 4, False)
        if x.invalid:
            return provider.reply(x.lang, 5, False)
        if x.decision.contact_available:
            return provider.reply(x.lang, 4, False)
        goal = (
            "consent"
            if x.c.phone and (x.policy.recognition or x.state.get("freshPhone"))
            else "both"
        )
        if x.state.get(goal, 0) > x.policy.retries:
            return provider.reply(x.lang, 4, False)
        if goal == "both" and x.policy.timing == 2 and not x.state.get("intro"):
            x.state["intro"] = True
            return provider.reply(x.lang, 4, False)
        x.asking = goal
        return provider.reply(x.lang, 3 if goal == "consent" else 2, False)

    def line(key):
        return COPY[key][collection.LANGS.index(x.lang)]

    if collection.greeting(x.t):
        return line("more") if x.greeted else default
    if x.ready or x.intent == "Feedback":
        return default
    if x.invalid and x.capture and x.c.consent != "no":
        if x.state.get("invalid", 0) > x.policy.retries:
            return line("chat") + " " + line("more")
        x.asking = "invalid"
        return provider.reply(x.lang, 5, False)
    instruction = x.policy.instructions.get(str(x.dep.id), "default")
    if instruction == "default":
        instruction = {
            "Sales": "model",
            "Complaints": "issue",
            "Customer Support": "issue",
        }.get(x.intent, "more")
    if instruction == "model" and x.label:
        instruction = "more"
    ack = line(x.intent if x.intent in COPY else "General Support")
    if not x.capture or x.c.consent == "no":
        return (line("chat") if x.c.consent == "no" else ack) + " " + line(instruction)
    if not x.decision.requires_contact:
        return default
    if not x.th.pending and not x.c.phone:
        return default
    if x.decision.contact_available:
        return line(instruction)
    known = bool(
        x.c.phone
        and collection.private_number(reveal(x.c.phone))
        and (x.policy.recognition or x.state.get("freshPhone"))
    )
    goal = "consent" if known else "number" if x.c.consent == "yes" else "both"
    if known and x.c.consent == "yes":
        return line(instruction)
    if (
        x.policy.timing == 2
        and not x.state.get("intro")
        and not x.number
        and goal == "both"
    ):
        x.state["intro"] = True
        return ack + " " + line(instruction)
    count = x.state.get(goal, 0)
    if count > x.policy.retries:
        return line("chat") + " " + line(instruction)
    if goal == "consent":
        prompt = line("consent") if count else provider.reply(x.lang, 3, False)
    elif goal == "both":
        prompt = collection.PROMPTS["ask"][collection.LANGS.index(x.lang)]
    else:
        prompt = (
            collection.prompt(x)
            if not x.c.phone
            else collection.PROMPTS["ask"][collection.LANGS.index(x.lang)]
        )
    x.asking = goal
    return (line("retry") if count else ack) + " " + prompt


def requested(x):
    if not x.asking:
        return
    x.state[x.asking] = x.state.get(x.asking, 0) + 1
    stage(x, "CONTACT_REQUESTED")
    stage(x, "AWAITING_CONSENT" if x.asking == "consent" else "AWAITING_CONTACT")
