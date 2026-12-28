"""Contact collection rules run after classification and before dispatch."""

import re
import phonenumbers as pn
from app.core.config import env
from app.agents import provider
from app.models import Lead, Message
from app.core.config import DEMO, reveal
from app.services.security import mask

LANGS = ["English", "Hindi", "Marathi", "Hinglish"]
PROMPTS = {
    "ask": [
        "Please share your number here privately if you’d like a callback. May our team call you? Reply yes or no.",
        "कॉल के लिए कृपया निजी चैट में अपना नंबर बताएं। क्या हमारी टीम आपको कॉल कर सकती है? हाँ या नहीं लिखें।",
        "कॉलसाठी खासगी चॅटमध्ये नंबर पाठवा. आमची टीम तुम्हाला कॉल करू शकते का? हो किंवा नाही लिहा.",
        "Callback ke liye apna number yahan private chat mein bhejiye. Kya hum aapko call kar sakte hain? Haan ya nahi likhiye.",
    ],
    "public": [
        "Please DM us privately so we can arrange a callback. Keep contact details out of public comments.",
        "कृपया कॉल के लिए हमें निजी संदेश भेजें। अपना नंबर यहाँ साझा न करें।",
        "कॉलसाठी आम्हाला खासगी संदेश पाठवा. तुमचा नंबर इथे लिहू नका.",
        "Callback ke liye humein DM karein. Apna number public comment mein mat likhiye.",
    ],
    "saved": [
        "Thank you. Your request has been recorded for our team.",
        "धन्यवाद। आपके अनुरोध की जानकारी हमारी टीम के लिए दर्ज कर ली गई है।",
        "धन्यवाद. तुमची विनंती आमच्या टीमसाठी नोंदवली आहे.",
        "Shukriya! Aapki request hamari team ke liye note kar li hai.",
    ],
    "greet": [
        "Hello! How can I help you today?",
        "नमस्ते! हम आपकी क्या मदद कर सकते हैं?",
        "नमस्कार! आम्ही तुम्हाला कशी मदत करू शकतो?",
        "Hello! Aaj hum aapki kya help kar sakte hain?",
    ],
    "yt": [
        "Please use our official private contact channel. Keep contact details private.",
        "कृपया हमारे आधिकारिक निजी संपर्क का उपयोग करें। यहाँ नंबर न लिखें।",
        "कृपया आमच्या अधिकृत खासगी संपर्काचा वापर करा. इथे नंबर लिहू नका.",
        "Official private contact se baat karein. Contact details private rakhein.",
    ],
}


REFERRAL = "YouTube (customer reported) · "


def private_number(text):
    # Do not choose on behalf of a customer who sent multiple numbers.
    numbers = {
        pn.format_number(m.number, pn.PhoneNumberFormat.E164)
        for m in pn.PhoneNumberMatcher(text, "IN")
        if pn.is_valid_number(m.number)
        and not m.number.extension
        and pn.number_type(m.number)
        in (pn.PhoneNumberType.MOBILE, pn.PhoneNumberType.FIXED_LINE_OR_MOBILE)
    }
    return next(iter(numbers)) if len(numbers) == 1 else ""


def youtube_intro(x):
    return (
        x.e.platform == "Instagram"
        and not x.comment
        and bool(
            re.fullmatch(
                r"(?:hi[, ]+|hello[, ]+)?(?:i(?:'m| am)? (?:came )?)?(?:from |via )?youtube(?: se| वरून| से)?",
                x.t,
            )
        )
    )


def youtube_referral(x):
    # Attribution is self-reported. Do not search another account by username,
    # transfer its conversation or use a referral as contact consent.
    if x.e.platform != "Instagram" or x.comment:
        return False
    if re.search(r"^(?:(?:i came )?from |via )?youtube\b|(?:from|via) youtube\b", x.t):
        return True
    prior = (
        x.db.query(Message)
        .filter(
            Message.thread == x.th.id,
            Message.id < x.msg.id,
            Message.sender == "Customer",
            Message.kind == "DM",
        )
        .order_by(Message.id.desc())
        .first()
    )
    return bool(prior and (prior.decision or {}).get("youtubeIntro"))


def declined(t):
    # Exclude device faults and missing model identifiers, not a later refusal.
    t = re.sub(
        r"\b(?:model|serial|order|tracking|part) number (?:nahi|nhi|nahin) (?:pata|mila|hai)\b"
        r"|\b(?:phone|mobile) (?:nahi|nhi|nahin) (?:chal|chala|chalta|mil|hai|hua|ho)\b"
        r"|\bno call (?:recording|feature|support)\b",
        " ", t.casefold(),
    )
    return bool(
        re.search(
            r"\b(?:do not|don['’]t|won['’]t|cannot|can['’]t|prefer not to|not comfortable) (?:want to )?(?:share|give|provide|send)\b|\bno (?:calls?|thanks|number)\b|\b(?:number|phone|mobile) (?:nahi|nhi|nahin|नहीं|नको|नाही)|\b(?:chat|dm|text) only\b|कॉल नको|नंबर नहीं|do not call|don['’]t call|do not consent|don['’]t consent|no consent|stop calling|never call|call mat kar|कॉल मत|कॉल करू नका|फोन करू नका|फोन मत",
            t,
        )
    )


def greeting(t):
    return bool(re.fullmatch(r"(hi+|hey|hello|namaste|नमस्ते|नमस्कार|नमस्ते जी)[ !?.]*", t))


def topic(t):
    if re.search(
        r"dealer|partnership|collab|promotion|डीलर|साझेदारी|भागीदारी|जाहिरात|प्रचार", t
    ):
        return "Marketing"
    if re.search(
        r"bad product|defect|broken|technical (issue|problem)|not working|kaam nahi|ach+a nahi|खराब|चालत नाही|काम नहीं",
        t,
    ):
        return "Complaints"
    if re.search(r"callback|call back|call me|call karo|कॉल कर|फोन कर", t):
        return "Sales"


def reply(x, body):
    if x.lang not in LANGS:
        return body

    def line(k):
        return PROMPTS[k][LANGS.index(x.lang)]

    if youtube_intro(x):
        return [
            "Welcome from YouTube! Which product did you see, and what would you like to know?",
            "YouTube से आपका स्वागत है! आपने कौन सा उत्पाद देखा और क्या जानना चाहते हैं?",
            "YouTube वरून आलात, स्वागत आहे! कोणते उत्पादन पाहिले आणि काय जाणून घ्यायचे आहे?",
            "YouTube se aaye hain, welcome! Kaunsa product dekha aur kya jaanna hai?",
        ][LANGS.index(x.lang)]
    if greeting(x.t):
        return line("greet")
    if x.ready:
        if not x.comment:
            if not x.th.department:
                return line("saved")
            team = x.dep.name
            if x.lang == "Hinglish":
                return f"Shukriya! Aapki request {team} team ke liye darj ho gayi hai."
            if x.lang == "English" and x.intent != "Complaints":
                return f"Thank you! Your request has been recorded for our {team} team."
        return (
            body if x.lang == "English" and x.intent == "Complaints" else line("saved")
        )
    if not x.comment and x.c.consent != "no" and x.decision.requires_contact:
        if x.invalid:
            return provider.reply(x.lang, 5, False)
        if not x.th.pending or x.th.intake == "Collecting information":
            if x.th.intake == "Completed":
                return line("saved")
            return [
                "What can our team help with?",
                "आपको किस बारे में मदद चाहिए?",
                "तुम्हाला कशासाठी मदत हवी आहे?",
                "Aapko kis baare mein help chahiye?",
            ][LANGS.index(x.lang)]
        return prompt(x)
    if x.c.consent == "no" or x.intent not in (
        "Sales",
        "General Support",
        "Complaints",
        "Marketing",
        "Business Development",
        "Customer Support",
    ):
        return body
    if x.comment:
        if x.e.platform == "YouTube":
            url = env("CONTACT_URL", "")
            if x.ig_contact:
                return line("yt") + " Instagram DM " + x.ig_contact
            if url.startswith("https://"):
                return line("yt") + " " + url
            return body
        if x.intent in (
            "Marketing",
            "Business Development",
            "Customer Support",
        ) or not re.search(r"DM|private|निजी|खासगी", body, re.I):
            return (body + " " if x.intent == "Complaints" else "") + line("public")
        return body
    return body


def existing(x):
    if x.intent == "Sales" and x.product and x.e.platform in ("Instagram", "Facebook"):
        from app.services.interests import find

        return find(x)
    query = (
        x.db.query(Lead)
        .filter_by(thread=x.th.id, intent=x.intent, department=x.th.department)
        .filter(~Lead.status.in_(["Converted", "Resolved", "Closed"]))
    )

    def normalize(s):
        text = " ".join(s.casefold().strip(" !?.।").split())
        if x.e.platform == "Instagram" and not x.comment:
            text = re.sub(
                r"^(?:(?:i came )?from |via )?youtube(?:\s+se)?[\s:,-]+", "", text
            )
        return text

    for l in query.order_by(Lead.id.desc()):
        if (
            normalize(l.query) == normalize(x.query)
            and (
                not l.product_text
                or not x.label
                or l.product_text.casefold() == x.label.casefold()
            )
            and (not l.product or not x.product or l.product == x.product.id)
        ):
            if not l.product and x.product:
                l.product = x.product.id
            return l


def callback_question(message):
    if (
        not message
        or message.sender != "AI"
        or message.kind not in ("DM", "Private reply")
    ):
        return False
    if message.status not in (
        "Delivery Verified",
        "Delivered",
        "Sent",
        "Read",
    ) and not (DEMO and message.status == "Preview"):
        return False
    body = reveal(message.body)
    if (message.decision or {}).get("callbackScope"):
        return True
    from app.services.capture import COPY

    return any(
        body.endswith(question)
        for question in PROMPTS["ask"]
        + list(COPY["consent"])
        + [provider.reply(lang, 3, False) for lang in provider.copy]
        + [provider.reply(lang, 2, False) for lang in provider.copy]
    )


def last_private(x):
    return (
        x.db.query(Message)
        .filter(
            Message.thread == x.th.id,
            Message.id < x.msg.id,
            Message.kind.in_(("DM", "Private reply")),
        )
        .order_by(Message.id.desc())
        .first()
    )


def asked(x):
    return callback_question(last_private(x))


def product_label(x):
    # Keep unlisted items out of the publishing catalog. Accept only words
    # actually present in the inquiry.
    text = mask(x.analysis_text).strip(" !?.")
    if x.model and x.model.product:
        name = x.model.product.strip()
        if (
            len(name) <= 70
            and name.casefold() in text.casefold()
            and re.fullmatch(r"[\w -]+", name)
            and name.lower() not in ("product", "price", "unknown", "camera", "solar")
        ):
            return name.title()
    found = re.search(
        r"(?i)\b(?:solara? (?:cctv )?camera|wireless headphones|solar panel|security camera)\b",
        text,
    )
    if found:
        return found[0].title()
    found = re.search(
        r"(?i)^(?:what is the price of |price of |i want to buy |mujhe )?([a-z][\w-]*(?: [\w-]+){0,4}?)(?: (?:ka |ki |ke )?(?:price|cost|rate|kitne|kitna|kharab|not working|is broken)\b)",
        text,
    )
    if found and not re.search(
        r"(?i)\b(what|the|its|is|please|tell|this|product|bhai|iska|kya|your|my|hi|hello|mera|aap|mujhe)\b",
        found[1],
    ):
        return found[1].title()
    return ""


def summary(intent, product, query):
    return " · ".join(v for v in (intent, product, mask(query)[:240]) if v)


def support(text):
    return bool(
        re.search(r"\b(help|assist|support|madad|guidance|assistance)\b|मदद|मदत", text)
    )


def prompt(x):
    index = LANGS.index(x.lang)
    if x.c.phone:
        return provider.reply(x.lang, 3, False)
    if x.c.consent == "yes":
        return [
            "Please send your phone number here privately.",
            "कृपया अपना नंबर निजी चैट में भेजें।",
            "कृपया तुमचा क्रमांक खासगी चॅटमध्ये पाठवा.",
            "Apna mobile number yahan private chat mein bhej dijiye.",
        ][index]
    return PROMPTS["ask"][index]
