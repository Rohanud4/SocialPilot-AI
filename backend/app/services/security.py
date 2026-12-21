import hashlib
import hmac
import re
import secrets

import phonenumbers as pn
from fastapi import HTTPException

from app.core.config import DEMO, SECRET, env, reveal
from app.models import Account, Dept, Product, Role, Session, Settings, User, engine


def digest(value):
    return hmac.new(SECRET.encode(), value.encode(), "sha256").hexdigest()


def password(value, salt=None):
    salt = salt or secrets.token_hex(16)
    return (
        salt
        + ":"
        + hashlib.scrypt(value.encode(), salt=salt.encode(), n=16384, r=8, p=1).hex()
    )


def require(ok, message="Forbidden", code=403):
    if not ok:
        raise HTTPException(code, message)


def phone(text):
    for m in pn.PhoneNumberMatcher(text, "IN"):
        if pn.is_valid_number(m.number):
            return pn.format_number(m.number, pn.PhoneNumberFormat.E164)
    return ""


def public_number(text):
    # Also protect plausible digit strings that fail country-specific validation.
    # This detector never supplies contact data or evidence of consent.
    return bool(phone(text) or re.search(r"\d(?:[\s().+\-/]*\d){6,}", text))


def public_contact_request(text):
    # Guard both manual submissions and already queued public replies.
    return bool(
        re.search(
            r"\b(?:share|send|post|drop|provide|leave|give|batao|bhejo|what is|what’s|what's)\s+(?:(?:me|us|your|a|the|phone|mobile|contact|cell|whatsapp|apna)\s+){0,5}(?:number|phone|mobile)\b"
            r"|\b(?:number|mobile|phone)\s+(?:please|share|do|de|bhej\w*|bata\w*)\b"
            r"|(?:नंबर|नम्बर|क्रमांक)\s*(?:बताएं|बताओ|दें|भेजें|लिखें|पाठवा|द्या|सांगा|शेअर करा|तुमचा|शेयर करें)",
            text,
            re.I,
        )
    )


def mask(t):
    return re.sub(r"\S+@\S+|\d[\d\s().+/-]{4,}\d", "[private]", t or "")


def safe_preview(token):
    lines = reveal(token).splitlines()
    return "\n".join(
        line if re.fullmatch(r"(Lead|Complaint) ID: (LD|CP)-\d+", line) else mask(line)
        for line in lines
    )


def masked(token):
    return "•••• " + reveal(token)[-4:] if token else ""


def add(db, row):
    db.add(row)
    db.flush()
    return row


routes = {
    "Sales": "price,cost,buy,purchase,order now,quote,quotation,discount,availability,available,kitna,rate,कीमत,किंमत,दाम,भाव,કિંમત,விலை,ధర,দাম",
    "Complaints": "damaged,broken,defect,poor,bad service,complaint,kharab,खराब,तुट,not working,terrible",
    "Customer Support": "refund,replace,warranty,order,delivery,tracking",
    "Marketing": "collab,promotion,influencer,advertis",
    "Business Development": "dealer,distribut,partner,bulk",
    "General Support": "",
}


def seed():
    with Session.begin() as db:
        if db.query(Account).filter(Account.demo != DEMO).first():
            raise RuntimeError("Use a separate database per mode")
        for i, (name, k) in enumerate(routes.items(), 1):
            if not db.get(Dept, i):
                add(
                    db,
                    Dept(
                        id=i,
                        name=name,
                        keywords=k,
                        fallback=6 if i != 6 and db.get(Dept, 6) else None,
                    ),
                )
        for i, name in enumerate(["admin", "employee"], 1):
            if not db.get(Role, i):
                add(db, Role(id=i, name=name))
            pw = env(name.upper() + "_PASSWORD")
            existing = db.query(User).filter_by(name=name).first()
            if DEMO and i == 1 and pw and existing and existing.role == 1:
                # A password may be configured after the first passwordless demo run.
                if not hmac.compare_digest(
                    password(pw, existing.password.split(":")[0]), existing.password
                ):
                    existing.password = password(pw)
                    existing.session = ""
            if (pw or (DEMO and i == 1)) and not existing:
                add(
                    db,
                    User(
                        name=name,
                        role=i,
                        password=password(pw or secrets.token_hex()),
                        department=int(env("EMPLOYEE_DEPARTMENT", "1"))
                        if i == 2
                        else None,
                    ),
                )
        if not db.get(Settings, 1):
            add(db, Settings(id=1))
        if DEMO:
            for p in ["Instagram", "Facebook", "YouTube", "WhatsApp"]:
                if not db.query(Account).filter_by(platform=p, demo=True).first():
                    add(
                        db,
                        Account(
                            platform=p,
                            name="Studio North",
                            external="demo-" + p,
                            permissions="Simulation only",
                        ),
                    )
            if not db.query(Product).first():
                for name in ["Wireless Headphones", "Studio Speaker", "Smart Watch"]:
                    add(db, Product(name=name))
        if engine.dialect.name == "postgresql":
            from sqlalchemy import text

            for table in ["roles", "departments", "ai_settings"]:
                db.execute(
                    text(
                        f"SELECT setval(pg_get_serial_sequence('{table}','id'),max(id)) FROM {table}"
                    )
                )
