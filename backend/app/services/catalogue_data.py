"""Idempotent catalogue import and compact response-example retrieval."""
import csv
import re
from functools import lru_cache
from pathlib import Path

from app.models import Product, ResponseExample, Session

DATA = Path(__file__).resolve().parents[2] / "data"


def rows(name):
    with (DATA / name).open(encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


def inr(value):
    value = (value or "").strip()
    match = re.fullmatch(r"(?:₹|INR\s*|Rs\.?\s*)?\s*([\d,]+(?:\.\d{1,2})?)", value, re.I)
    return match[1].replace(",", "") if match else ""


def import_data(db):
    products = examples = 0
    existing = db.query(Product).all()
    by_source = {(p.details or {}).get("sourceId"): p for p in existing
                 if (p.details or {}).get("sourceId")}
    by_name = {p.name: p for p in existing}
    for r in rows("gbru_all_products.csv"):
        key = "gbru:" + r["sr_no"].strip()
        name = r["product_title"].strip()
        p = by_source.get(key) or by_name.get(name) or Product(name=name)
        db.add(p)
        by_source[key] = by_name[name] = p
        p.details = {
            **(p.details or {}), "sourceId": key, "price": inr(r["selling_price"]),
            "currency": "INR", "mrp": inr(r["mrp"]), "discount": r["discount"].strip(),
            "moq": r["moq"].strip(), "summary": r["card_summary"].strip(),
            "url": r["product_url"].strip(), "image": r["image_url"].strip(),
            "description": r["full_page_details"].strip(),
        }
        products += 1
    for r in rows("socialpilot_response_dataset.csv"):
        key = r["id"].strip()
        item = db.query(ResponseExample).filter_by(source_id=key).first() or ResponseExample(source_id=key)
        for k in ("message", "language", "intent", "sentiment", "reply", "action", "department", "channel"):
            setattr(item, k, r[k].strip())
        for k in ("requires_live_data", "moderation_review", "auto_delete"):
            setattr(item, k, r[k].strip().lower() in ("true", "1", "yes"))
        db.add(item)
        examples += 1
    db.flush()
    return products, examples


@lru_cache(maxsize=1024)
def tokens(text):
    return frozenset(re.findall(r"\w+", text.casefold()))


def guidance(db, text, lang):
    language = {"English": "en", "Hindi": "hi", "Marathi": "hi", "Hinglish": "hinglish"}.get(lang, "en")
    words = tokens(text)
    candidates = db.query(ResponseExample).filter(ResponseExample.language == language).all()
    ranked = sorted(candidates, key=lambda r: len(words & tokens(r.message)), reverse=True)
    return [dict(message=r.message[:250], reply=r.reply[:500], intent=r.intent,
                 action=r.action, department=r.department, requires_live_data=r.requires_live_data,
                 moderation_review=r.moderation_review) for r in ranked[:3]]


def product_answer(product, text, lang):
    from app.services.security import mask

    d = product.details or {}
    if re.search(r"(?i)price|cost|rate|कीमत|किंमत|भाव|kitna|kimat|keemat", text):
        if d.get("price") and d.get("currency") == "INR":
            return f"{product.name} · INR {d['price']}."
    if re.search(r"(?i)features?|specs?|details|विशेषत|तपशील|जानकारी", text):
        summary = re.sub(r"<[^>]+>", " ", d.get("summary") or "")
        if summary:
            return mask(" ".join(summary.split()))[:350]
    return ""


THANKS = {
    "English": "Thank you for sharing your contact number. Our team will contact you shortly.",
    "Hinglish": "Thank you! Aapka contact number receive ho gaya hai. Hamari team jald hi aapse contact karegi.",
    "Hindi": "धन्यवाद! आपका संपर्क नंबर प्राप्त हो गया है। हमारी टीम जल्द ही आपसे संपर्क करेगी।",
    "Marathi": "धन्यवाद! आपला संपर्क क्रमांक प्राप्त झाला आहे. आमची टीम लवकरच आपल्याशी संपर्क साधेल.",
}


if __name__ == "__main__":
    with Session.begin() as db:
        print("Imported products and examples:", *import_data(db))
