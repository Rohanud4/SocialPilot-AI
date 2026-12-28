import hashlib
import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.config import DEMO, approved, env, reveal, seal
from app.models import Account, Audit, Customer, Message, Notice, Product, Thread, queue
from app.services.security import add


def delivery_error(code):
    # Only fixed descriptions go into logs. Provider text may include recipient data.
    descriptions = {
        190: "Access token invalid or expired",
        131026: "Message undeliverable",
        131030: "Recipient outside the test allowlist",
        131047: "Customer service window closed",
        131031: "Account locked",
        132000: "Template parameter count mismatch",
        132001: "Template or language unavailable",
        133010: "Sender number unregistered",
    }
    if type(code) is not int or not 0 < code < 10**9:
        return "Unknown WhatsApp error"
    return f"{code} · {descriptions.get(code, 'Check Meta error details')}"


def template_name(l):
    return env(
        "WHATSAPP_COMPLAINT_TEMPLATE"
        if l.intent == "Complaints"
        else "WHATSAPP_LEAD_TEMPLATE"
    )


def fresh(db, lead, customer):
    source = (
        db.query(Message)
        .filter_by(thread=lead.thread, event=lead.event, sender="Customer")
        .first()
    )
    account = db.get(Account, customer.account)
    if not source or not source.external or not account or account.demo:
        return False
    try:
        start = datetime.fromisoformat(env("WHATSAPP_FORWARD_FROM", ""))
        if any(
            datetime.fromisoformat(t) < start
            for t in (
                lead.created,
                source.source_time,
            )
        ):
            return False
    except (TypeError, ValueError):
        return False
    flags = source.decision or {}
    markers = r"(?i)\b(?:test|dummy|synthetic|demo|sample|sp-[0-9a-f]{8})\b"
    return not (
        any(flags.get(k) for k in ("historicalRecovery", "is_test", "test", "sample"))
        or re.search(
            markers,
            f"{customer.external} {source.external} {lead.query} {reveal(source.body)}",
        )
    )


def recipient_state(db, dep):
    if not dep or not dep.enabled:
        return "Disabled"
    if not dep.phone:
        return "Add destination"
    if not dep.optin:
        return "Recipient opt-in required"
    number = env("WHATSAPP_PHONE_NUMBER_ID")
    account = (
        db.query(Account)
        .filter_by(platform="WhatsApp", external=number, demo=False, status="Connected")
        .first()
    )
    if not account or account.page_id != env("WHATSAPP_BUSINESS_ACCOUNT_ID"):
        return "Connect Meta sender"
    destination = reveal(dep.phone).lstrip("+")
    key = "wa-" + hashlib.sha256((number + ":" + destination).encode()).hexdigest()
    customer = db.query(Customer).filter_by(account=account.id, external=key).first()
    if customer:
        if customer.consent == "no":
            return "Recipient opted out"
        latest = (
            db.query(Message)
            .join(Thread, Thread.id == Message.thread)
            .filter(
                Thread.customer == customer.id,
                Message.sender == "Customer",
                Message.external.startswith("wamid."),
                Message.source_time <= datetime.now(UTC).isoformat(),
            )
            .order_by(Message.source_time.desc())
            .first()
        )
        if latest and datetime.fromisoformat(latest.source_time) > datetime.now(
            UTC
        ) - timedelta(hours=24):
            return "Active chat"
    return (
        "Template configured"
        if env(
            "WHATSAPP_COMPLAINT_TEMPLATE"
            if dep.name == "Complaints"
            else "WHATSAPP_LEAD_TEMPLATE"
        )
        else "Open chat or approve template"
    )


def route_status(db, dep):
    return "Meta WhatsApp · " + (
        recipient_state(db, dep) if approved("notify") else "Forwarding off"
    )


def blockers(db, dep, l):
    from app.services.security import phone

    reasons = []
    if l and (l.capture or {}).get("pendingProductConsent"):
        reasons.append("Product callback consent pending")
    if not approved("notify"):
        reasons.append("WhatsApp sending disabled")
    if not dep.enabled:
        reasons.append("Department disabled")
    if not dep.optin:
        reasons.append("Recipient opt-in missing")
    if not dep.phone or not phone(reveal(dep.phone)):
        reasons.append("Department number missing or invalid")
    state = recipient_state(db, dep)
    if state == "Recipient opted out":
        reasons.append(state)
    if not env("WHATSAPP_ACCESS_TOKEN"):
        reasons.append("Missing Meta access token")
    if not DEMO:
        customer = db.get(Customer, db.get(Thread, l.thread).customer)
        cap = l.capture or {}
        if not fresh(db, l, customer):
            reasons.append("Excluded historical, test or unverified lead")
        if (
            dep.name != l.intent
            or dep.name not in ("Sales", "Complaints")
            or l.department != dep.id
        ):
            reasons.append("Department mismatch")
        if (
            customer.consent != "yes"
            or not phone(reveal(customer.phone))
            or cap.get("consentCustomer", customer.id) != customer.id
            or not cap.get("consentAt")
            or cap.get("consent", "yes") != "yes"
            or l.status in ("Pending Consent", "Closed", "Resolved")
        ):
            reasons.append("Current callback consent required")
    if state != "Active chat" and not template_name(l):
        reasons.append(
            "Missing "
            + (
                "WHATSAPP_COMPLAINT_TEMPLATE"
                if l.intent == "Complaints"
                else "WHATSAPP_LEAD_TEMPLATE"
            )
        )
    if not env("WHATSAPP_BUSINESS_ACCOUNT_ID"):
        reasons.append("Missing WhatsApp business account")
    if (
        not db.query(Account)
        .filter_by(
            platform="WhatsApp",
            status="Connected",
            demo=False,
            external=env("WHATSAPP_PHONE_NUMBER_ID"),
        )
        .first()
    ):
        reasons.append("Connect a verified WhatsApp sender")
    return " · ".join(reasons)


def values(db, dep, l):
    c = db.get(Customer, db.get(Thread, l.thread).customer)
    date = datetime.fromisoformat(l.created).astimezone(ZoneInfo("Asia/Kolkata"))
    return [
        l.code,
        c.contact_name or (c.name if c.name != "Unavailable" else "Not provided"),
        reveal(c.phone),
        db.get(Product, l.product).name
        if l.product
        else l.product_text or "Not specified",
        db.get(Account, c.account).platform,
        l.query,
        dep.name,
        l.summary or l.intent + " · " + l.query,
        date.strftime("%d/%m/%Y"),
        date.strftime("%I:%M %p IST"),
    ]


def render(params):
    labels = [
        "Lead ID",
        "Customer Name",
        "Phone Number",
        "Product",
        "Platform",
        "Customer Query",
        "Department",
        "Conversation Summary",
        "Date",
        "Time",
    ]
    return "\n".join(
        [
            "NEW CUSTOMER LEAD",
            *(f"{label}: {value}" for label, value in zip(labels, params)),
        ]
    )


def verify_template(a, l):
    from app.integrations import social

    waba = env("WHATSAPP_BUSINESS_ACCOUNT_ID")
    debug = social.request(
        "GET",
        social.GRAPH + "debug_token",
        env("META_APP_ID") + "|" + env("META_APP_SECRET"),
        params={"input_token": social.token(a)},
    ).json()["data"]
    if (
        not debug.get("is_valid")
        or debug.get("app_id") != env("META_APP_ID")
        or "whatsapp_business_messaging" not in debug.get("scopes", [])
    ):
        return "WhatsApp token or messaging permission invalid"
    numbers = social.graph(
        a,
        waba + "/phone_numbers",
        params={"fields": "id,status,code_verification_status", "limit": 100},
    )
    if not any(
        v.get("id") == a.external
        and v.get("status") == "CONNECTED"
        and v.get("code_verification_status") == "VERIFIED"
        for v in numbers.get("data", [])
    ):
        return "Sender not verified and connected on this business account"
    templates = social.graph(
        a,
        waba + "/message_templates",
        params={"name": template_name(l), "fields": "name,status,language,components"},
    )
    expected = render(["{{" + str(i) + "}}" for i in range(1, 11)])
    for t in templates.get("data", []):
        if (
            t.get("name") == template_name(l)
            and t.get("language") == env("WHATSAPP_LANGUAGE", "en_US")
            and t.get("status") == "APPROVED"
        ):
            if any(
                c.get("type") == "BODY" and c.get("text", "").strip() == expected
                for c in t.get("components", [])
            ):
                return ""
    return "Approved template, language or ten-field lead format unavailable"


def cancel_pending(db, customer):
    from app.models import Job, Lead

    for n in (
        db.query(Notice)
        .join(Lead, Lead.id == Notice.lead)
        .join(Thread, Thread.id == Lead.thread)
        .filter(
            Thread.customer == customer.id,
            Notice.status.in_(["Queued", "Pending", "Draft"]),
            Notice.external == "",
        )
    ):
        job = db.query(Job).filter(Job.kind == "notify", Job.target == n.id).first()
        if job and job.state in ("Queued", "Pending"):
            n.status = job.state = "Failed"
            n.error = job.error = "Callback consent withdrawn or contact changed"
            n.preview = ""
            db.add(
                Audit(
                    action="WhatsApp cancelled",
                    department=n.department,
                    detail=f"Notice #{n.id}",
                )
            )


def notification(db, dep, lead=None):
    if lead:
        previous = db.query(Notice).filter_by(lead=lead.id).first()
        if previous:
            return previous
    body = (
        render(values(db, dep, lead)) if lead else "SocialPilot AI · Test notification"
    )
    reason = blockers(db, dep, lead) if lead and not DEMO else ""
    n = add(
        db,
        Notice(
            department=dep.id,
            lead=lead.id if lead else None,
            preview=seal(body),
            status="Preview" if DEMO else "Pending" if reason else "Queued",
            error=reason,
        ),
    )
    if not DEMO:
        queue(db, "notify", n.id, state=n.status, error=reason)
    db.add(
        Audit(
            action="WhatsApp " + n.status,
            detail=dep.name,
            department=dep.id,
            platform="WhatsApp",
        )
    )
    return n
