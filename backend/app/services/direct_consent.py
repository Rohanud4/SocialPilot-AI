"""Recognize an explicit own-number callback and team-sharing request."""
import re

from app.services import collection


def unsafe(text):
    return collection.declined(text) or bool(re.search(
        r"\b(?:not|never|don't|don’t|dont|his|her|their|friend|someone|third.party|unless|if|"
        r"brother|sister|father|mother|wife|husband|colleague|courier|dealer|other person|"
        r"uska|uski|dost|mat|nahi|nhi)\b|नाही|नको|नहीं|मत|नका|दोस्त|मित्राचा", text.casefold()))


def permitted(text):
    clean = re.sub(r"(?<!\w)@[\w.]+", " ", text.casefold())
    if unsafe(clean):
        return ""
    number = collection.private_number(clean)
    callback = re.search(r"\b(?:call me|contact me|callback|call karo|mujhe call|sales team contact me|support team contact me)\b|मुझे कॉल|मला कॉल", clean)
    sharing = re.search(r"\b(?:share|sharing|send|forward|whatsapp)\b|शेअर|साझा", clean)
    team = re.search(r"\b(?:sales|support|complaints|team|department|whatsapp)\b|टीम|टीमला", clean)
    own = re.search(r"\b(?:my|me|mera|mujhe)\b|मेरा|माझा|मला|मुझे", clean)
    sales_permission = re.search(
        r"\b(?:share|send|forward) my (?:contact(?: details)?|(?:mobile |phone )?number|details)"
        r" (?:with|to) (?:your |the )?sales\b|\bsales (?:team )?(?:can |may )?(?:call|contact) me\b", clean)
    return number if number and (sales_permission or (callback and sharing and team and own)) else ""
