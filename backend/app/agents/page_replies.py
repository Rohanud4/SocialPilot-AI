"""Reviewed language-specific responses for Facebook and YouTube only."""

import re
from app.core.config import env

COPY = {
    "English": (
        "Hello! How can I help you today?",
        "We’re sorry to hear about your experience. Could you tell us what issue you faced with the product?",
        "Thank you for your interest! Please send us a private message with the product name so our team can help with pricing.",
        "Thank you for your interest! Please contact our team through our official contact details for pricing information.",
        "Which product or model are you interested in?",
        "Could you share a little more detail so we can help?",
    ),
    "Hinglish": (
        "Hello! Aaj hum aapki kya help kar sakte hain?",
        "Humein afsos hai ki aapka experience acha nahi raha. Kya aap bata sakte hain ki product mein kya problem aa rahi hai?",
        "Interest dikhane ke liye shukriya! Price ke liye product ka naam private message mein bhej dijiye.",
        "Price ke liye hamare channel ke official contact details se team ko contact kijiye.",
        "Aap kaunse product ya model ka price jaanna chahte hain?",
        "Thodi aur detail batayenge taaki hum help kar sakein?",
    ),
    "Hindi": (
        "नमस्ते! हम आपकी क्या मदद कर सकते हैं?",
        "हमें आपके अनुभव के लिए खेद है। उत्पाद में क्या समस्या आ रही है?",
        "धन्यवाद! कीमत के लिए कृपया उत्पाद का नाम निजी संदेश में भेजें।",
        "कीमत के लिए कृपया हमारे चैनल पर दिए आधिकारिक संपर्क का उपयोग करें।",
        "आप किस उत्पाद या मॉडल की कीमत जानना चाहते हैं?",
        "कृपया थोड़ा और बताएं ताकि हम मदद कर सकें।",
    ),
    "Marathi": (
        "नमस्कार! आम्ही तुम्हाला कशी मदत करू शकतो?",
        "तुमच्या अनुभवाबद्दल खेद आहे. उत्पादनात नेमकी काय समस्या येत आहे?",
        "धन्यवाद! किंमतीसाठी कृपया उत्पादनाचे नाव खासगी संदेशात पाठवा.",
        "किंमतीसाठी आमच्या चॅनेलवरील अधिकृत संपर्क तपशील वापरा.",
        "तुम्हाला कोणत्या उत्पादनाची किंवा मॉडेलची किंमत हवी आहे?",
        "कृपया थोडी अधिक माहिती द्या म्हणजे आम्ही मदत करू शकू.",
    ),
}


def category(text):
    if re.fullmatch(r"(?:hi+|hello|hey|नमस्ते|नमस्कार|namaste)[ !?.]*", text):
        return "greeting"
    if re.search(
        r"ach+h?a (?:nahi|nhi|nahin)|accha nahi|bad product|product is bad|अच्छा नहीं|चांगले नाही|चांगला नाही",
        text,
    ):
        return "complaint"
    if re.search(
        r"\b(price|pricing|cost|how much|kitne|kitna|kitni)\b|कीमत|किंमत", text
    ):
        return "price"
    return ""


def answer(x, default):
    lines = COPY.get(x.lang)
    if not lines or x.ready or x.t in ("yes", "no", "haan", "nahi"):
        return default
    topic = category(x.t)
    yt = x.e.platform == "YouTube"
    if topic == "greeting":
        return lines[0]
    if x.intent == "Complaints" or x.decision.moderation_category in (
        "Negative feedback",
        "Genuine complaint",
    ):
        return lines[1] if not x.cont else lines[5]
    if topic == "price" or x.intent == "Sales" and x.comment:
        url = env("CONTACT_URL", "")
        if yt and url.startswith("https://"):
            return lines[3] + " " + url
        return lines[3 if yt else 2 if x.comment else 4]
    if yt and x.intent != "Feedback" or x.intent == "General Support" and not x.cont:
        return lines[5]
    return default


# Use only reviewed copy and a connected handle. Never quote public input.
_HANDOFF = {
    "price": (
        "For a quote, mention YouTube and the product model in your message.",
        "कीमत जानने के लिए संदेश में YouTube और उत्पाद का मॉडल लिखें।",
        "किंमत जाणून घेण्यासाठी मेसेजमध्ये YouTube आणि मॉडेलचे नाव लिहा.",
        "Price ke liye message mein YouTube aur product ka model likhiye.",
    ),
    "bulk": (
        "For a bulk quote, please send the model and quantity privately.",
        "थोक भाव के लिए मॉडल और मात्रा निजी संदेश में भेजें।",
        "घाऊक दरासाठी मॉडेल आणि नगांची संख्या खासगी मेसेजमध्ये कळवा.",
        "Bulk quote ke liye model aur quantity private message mein bhejiye.",
    ),
    "warranty": (
        "Which model is this for? Please DM us the model so we can check its warranty.",
        "किस मॉडल की वारंटी जाननी है? कृपया मॉडल का नाम निजी संदेश में भेजें।",
        "कोणत्या मॉडेलची वॉरंटी हवी आहे? मॉडेलचे नाव खासगी मेसेजमध्ये पाठवा.",
        "Kis model ki warranty check karni hai? Model ka naam DM kar dijiye.",
    ),
    "price_followup": (
        "Please send the model or a link to this video privately so our team can check the price.",
        "कीमत की पुष्टि के लिए मॉडल या इस वीडियो का लिंक निजी संदेश में भेजें।",
        "किंमत तपासण्यासाठी मॉडेल किंवा या व्हिडिओची लिंक खासगी मेसेजमध्ये पाठवा.",
        "Price confirm karne ke liye model ya is video ka link DM kar dijiye.",
    ),
    "stock": (
        "To check stock, send the model and quantity you need.",
        "स्टॉक की जानकारी के लिए मॉडल और संख्या बताएं।",
        "साठा तपासण्यासाठी मॉडेल आणि किती नग हवे ते कळवा.",
        "Stock check karne ke liye model aur quantity bhejiye.",
    ),
    "delivery": (
        "For delivery options, send the product name and city privately.",
        "डिलीवरी की जानकारी के लिए निजी संदेश में उत्पाद और शहर का नाम भेजें।",
        "डिलिव्हरीसाठी खासगी मेसेजमध्ये उत्पादन आणि शहराचे नाव पाठवा.",
        "Delivery ke liye product aur city ka naam private mein bhejiye.",
    ),
    "callback": (
        "To request a callback, message us privately. Keep contact details out of comments.",
        "कॉल के लिए निजी संदेश भेजें। संपर्क जानकारी यहाँ न लिखें।",
        "कॉलसाठी खासगी मेसेज करा. संपर्काची माहिती इथे लिहू नका.",
        "Callback ke liye private message karein. Contact details yahan mat likhiye.",
    ),
    "issue": (
        "Sorry about the trouble. Please describe the issue in a private message.",
        "असुविधा के लिए खेद है। निजी संदेश में समस्या बताएं।",
        "त्रासाबद्दल क्षमस्व. खासगी मेसेजमध्ये अडचण कळवा.",
        "Pareshani ke liye sorry. Issue private message mein batayein.",
    ),
    "details": (
        "Thanks for the details. Please mention this YouTube video when you message our team.",
        "जानकारी के लिए धन्यवाद। टीम को संदेश भेजते समय इस YouTube वीडियो का ज़िक्र करें।",
        "माहितीसाठी धन्यवाद. टीमला मेसेज करताना या YouTube व्हिडिओचा उल्लेख करा.",
        "Details ke liye shukriya! Team ko message karte waqt is YouTube video ka zikr karein.",
    ),
    "sent": (
        "Thanks for messaging us. Please continue in the same private chat.",
        "संदेश भेजने के लिए धन्यवाद। उसी निजी चैट में बात जारी रखें।",
        "मेसेजबद्दल धन्यवाद. त्याच खासगी चॅटमध्ये बोलूया.",
        "Message ke liye shukriya! Usi private chat mein baat continue karein.",
    ),
}


def youtube_reply(x, default):
    if x.youtube_phone:
        return youtube_privacy(x.lang, x.ig_contact)
    if (
        x.intent == "Feedback"
        or x.c.consent == "no"
        or category(x.t) == "greeting"
        or not x.ig_contact
        or x.lang not in COPY
    ):
        return default
    if x.intent == "Complaints":
        topic = "issue"
    elif re.search(
        r"\b(?:dm sent|messaged you|sent (?:a )?dm|dm kar diya)\b|मैसेज भेज दिया|मेसेज केला",
        x.t,
    ):
        topic = "sent"
    elif re.search(r"warr?ant[yi]|guarantee|वारंटी|वॉरंटी", x.t):
        topic = "warranty"
    elif re.search(r"\b(?:bulk|wholesale|wholsale)\b|थोक|घाऊक", x.t):
        topic = "bulk"
    elif re.search(r"delivery|shipping|deliver|डिलीवरी|डिलिव्हरी|पहुंच", x.t):
        topic = "delivery"
    elif re.search(r"\b(?:stock|available|availability)\b|उपलब्ध|स्टॉक", x.t):
        topic = "stock"
    elif re.search(r"\bcall(?:back)?\b|कॉल|फोन कर", x.t):
        topic = "callback"
    elif x.yt_prior and category(x.t) == "price":
        topic = "price_followup"
    elif x.intent == "Sales" and not x.yt_prior:
        topic = "price"
    elif x.yt_prior or x.intent in (
        "Marketing",
        "Business Development",
        "Customer Support",
    ):
        topic = "details"
    else:
        return default
    index = ("English", "Hindi", "Marathi", "Hinglish").index(x.lang)
    text = _HANDOFF[topic][index]
    return text if topic == "sent" else f"{text} Instagram DM {x.ig_contact}"


def youtube_privacy(language, handle):
    # Never interpolate user text or a guessed account.
    lines = {
        "English": "For your privacy, please keep contact details out of public comments. Send us a private Instagram DM at",
        "Hinglish": "Apni privacy ke liye contact details public comments mein mat likhiye. Humein Instagram par private DM karein:",
        "Hindi": "अपनी संपर्क जानकारी सार्वजनिक टिप्पणी में साझा न करें। हमें Instagram पर निजी संदेश भेजें:",
        "Marathi": "तुमची संपर्क माहिती सार्वजनिक कमेंटमध्ये शेअर करू नका. आम्हाला Instagram वर खासगी संदेश पाठवा:",
    }
    return lines.get(language, lines["English"]) + " " + handle
