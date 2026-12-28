from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    ForeignKey,
    create_engine,
    event,
)
from sqlalchemy import Boolean as B
from sqlalchemy import Column as C
from sqlalchemy import Integer as I
from sqlalchemy import String as S
from sqlalchemy import UniqueConstraint as Unique
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.core.config import DEMO, URL


def now():
    return datetime.now(UTC).isoformat()


def fk(table, **kw):
    return C(I, ForeignKey(table + ".id"), index=True, **kw)


def s(default=""):
    return C(S, default=default)


class Base(DeclarativeBase):
    id = C(I, primary_key=True)
    created = C(S, default=now, index=True)
    updated = C(S, default=now, onupdate=now)


class Role(Base):
    __tablename__ = "roles"
    name = C(S, unique=True)


class Dept(Base):
    __tablename__ = "departments"
    name = C(S, unique=True)
    description = s()
    keywords = s()
    phone = s()
    enabled = C(B, default=True)
    optin = C(B, default=False)
    fallback = fk("departments")


class User(Base):
    __tablename__ = "users"
    name = C(S, unique=True)
    password = s()
    role = fk("roles")
    department = fk("departments")
    session = s()
    expires = s()


class Account(Base):
    __tablename__ = "social_accounts"
    platform = s()
    external = s()
    name = s()
    avatar = s()
    permissions = s()
    error = s()
    page_id = s()
    stats = C(JSON, default=dict)
    poll_cursor = s()
    token = s()
    refresh = s()
    expires = s()
    synced = s()
    status = s("Connected")
    demo = C(B, default=lambda: DEMO)
    __table_args__ = (Unique("platform", "external", "demo"),)


class Product(Base):
    __tablename__ = "products"
    name = C(S, unique=True)
    details = C(JSON, nullable=True)


class ResponseExample(Base):
    __tablename__ = "response_examples"
    source_id = C(S, unique=True, index=True)
    message = s()
    language = C(S, index=True)
    intent = C(S, index=True)
    sentiment = s()
    reply = s()
    action = s()
    department = s()
    channel = s()
    requires_live_data = C(B, default=False)
    moderation_review = C(B, default=False)
    auto_delete = C(B, default=False)


class Media(Base):
    __tablename__ = "media_assets"
    file = C(S, unique=True)
    kind = s()


class Post(Base):
    __tablename__ = "posts"
    caption = s()
    title = s()
    description = s()
    product = fk("products")
    media = fk("media_assets")
    request = C(S, unique=True)
    additional = C(JSON, default=list)
    tags = C(JSON, default=list)
    visibility = s("private")


class Publication(Base):
    __tablename__ = "published_posts"
    post = fk("posts")
    account = fk("social_accounts")
    external = s()
    status = s("Scheduled")
    published = s()
    error = s()
    due = s()
    container = s()
    children = C(JSON, default=list)
    url = s()
    authorized_at = C(S)
    upload_session = C(S)
    facebook_reel = C(B)
    facebook_evidence = C(JSON)
    __table_args__ = (Unique("post", "account"),)


class Customer(Base):
    verified_root = fk("customers")
    contact_name = s()
    username = s()
    __tablename__ = "customers"
    account = fk("social_accounts")
    external = s()
    name = s("Unavailable")
    language = s()
    phone = s()
    consent = s("unknown")
    __table_args__ = (Unique("account", "external"),)


class Thread(Base):
    capture = C(JSON, nullable=True)
    __tablename__ = "conversations"
    customer = fk("customers", unique=True)
    owner = s("AI")
    status = s("Open")
    department = fk("departments")
    product = fk("products")
    intake = s("New inquiry")
    product_text = s()
    summary = s()
    pending = s()
    query = s()
    unread = C(I, default=0)
    last = s()
    manual = C(B, default=False)


class Consent(Base):
    __tablename__ = "contact_consents"
    customer = fk("customers")
    decision = s()
    source = s()


class Event(Base):
    __tablename__ = "webhook_events"
    account = fk("social_accounts")
    external = s()
    payload = s()
    __table_args__ = (Unique("account", "external"),)


class Delivery(Base):
    __tablename__ = "incoming_deliveries"
    signature = C(S, unique=True)
    payload = s()
    source = s()


class Processed(Base):
    __tablename__ = "processed_events"
    event = fk("webhook_events", unique=True)
    trace = C(JSON)


class Message(Base):
    interest_lead = fk("leads")
    interest_product = fk("products")
    interest_consent = C(S)
    post_url = C(S)
    __tablename__ = "messages"
    thread = fk("conversations")
    event = fk("webhook_events")
    kind = s()
    sender = s()
    body = s()
    external = s()
    status = s("Received")
    intent = s()
    language = s()
    source_time = s()
    decision = C(JSON)
    reply_key = C(S, unique=True, index=True)
    error = s()


class Comment(Base):
    __tablename__ = "comments"
    message = fk("messages", unique=True)
    post = s()
    product = fk("products")
    category = s()
    confidence = C(S)
    visibility = s("Visible")
    reason = s()
    action = s()
    status = s("Visible")


class Review(Base):
    __tablename__ = "moderation_logs"
    comment = fk("comments")
    action = s()
    actor = s()
    result = s()
    authorized = C(B, default=False)


class Lead(Base):
    capture = C(JSON, nullable=True)
    __tablename__ = "leads"
    event = fk("webhook_events", unique=True)
    thread = fk("conversations")
    department = fk("departments")
    product = fk("products")
    query = s()
    status = s("New")
    product_text = s()
    summary = s()
    intent = s()

    @property
    def code(self):
        return ("CP" if self.intent == "Complaints" else "LD") + f"-{self.id:06}"


class Complaint(Base):
    __tablename__ = "complaints"
    lead = fk("leads", unique=True)


class Notice(Base):
    __tablename__ = "notification_logs"
    lead = fk("leads", unique=True)
    department = fk("departments")
    status = s("Queued")
    external = s()
    error = s()
    preview = s()


class Job(Base):
    __tablename__ = "scheduled_jobs"
    key = C(S, unique=True)
    kind = s()
    target = C(I)
    due = C(S, default=now, index=True)
    state = s("Queued")
    attempts = C(I, default=0)
    error = s()
    demo = C(B, default=lambda: DEMO)


class ReplyChannel(Base):
    __tablename__ = "reply_channels"
    account = fk("social_accounts", nullable=False)
    kind = C(S, nullable=False)
    enabled = C(B, default=False)
    since = s()
    verified = s()
    test_text = s()
    deadline = s()
    test_event = C(I)
    result = s()
    __table_args__ = (Unique("account", "kind"),)


class Settings(Base):
    comment_policy = C(JSON, nullable=True)
    capture = C(JSON, nullable=True)
    __tablename__ = "ai_settings"
    enabled = C(B, default=True)
    automation = C(B, default=False)
    auto_comments = C(B, default=False)
    auto_dms = C(B, default=False)
    auto_hide = C(B, default=False)
    fallback = C(B, default=True)
    retention = C(I, default=90)
    private = C(B, default=False)


class CommentCase(Base):
    __tablename__ = "comment_cases"
    comment = fk("comments", unique=True, nullable=False)
    thread = fk("conversations", nullable=False)
    department = fk("departments")
    lead = fk("leads")
    private_message = fk("messages")
    parent = fk("comment_cases")
    kind = s()
    category = s()
    priority = s()
    status = s()
    resolved = s()
    phone = s()
    consent = s()
    context = C(JSON, nullable=False)


class Audit(Base):
    __tablename__ = "activity_logs"
    action = s()
    detail = s()
    platform = s()
    department = fk("departments")


engine = create_engine(URL, pool_pre_ping=True, hide_parameters=True)
if engine.dialect.name == "sqlite":

    @event.listens_for(engine, "connect")
    def pragmas(db, _):
        db.isolation_level = None
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=15000")
        db.execute("PRAGMA journal_mode=WAL")

    @event.listens_for(engine, "begin")
    def begin(conn):
        conn.exec_driver_sql("BEGIN")


Session = sessionmaker(engine, expire_on_commit=False)


def queue(db, kind, target, **kw):
    j = Job(kind=kind, target=target, key=f"{kind}:{target}", **kw)
    db.add(j)
    return j
