from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class Input(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, str_max_length=4000
    )


class Incoming(Input):
    event: str = Field(
        default_factory=lambda: uuid4().hex, min_length=1, max_length=200
    )
    platform: Literal["Facebook", "Instagram", "YouTube"] = "Instagram"
    kind: Literal["DM", "Comment"] = "Comment"
    customer: str = Field(default="rahul-demo", min_length=1, max_length=150)
    name: str = Field(default="Rahul Sharma", max_length=100)
    text: str = Field(min_length=1)
    product: int | None = None
    consent: Literal["yes", "no", "unknown"] = "unknown"
    post: str = ""
    time: str = ""


class Decision(Input):
    language: str
    style: str
    intent: Literal[
        "Sales",
        "Complaints",
        "Customer Support",
        "Marketing",
        "Business Development",
        "General Support",
        "Feedback",
    ]
    department: str
    sentiment: Literal["positive", "negative", "neutral"]
    moderation_category: Literal[
        "Positive feedback",
        "General inquiry",
        "Sales inquiry",
        "Genuine complaint",
        "Negative feedback",
        "Suspicious link",
        "Spam",
        "Abusive language",
        "Harassment",
        "Scam",
        "Threatening content",
        "Unclear content",
    ]
    moderation_action: Literal["allow", "review", "hide", "delete"]
    confidence: float | None = Field(default=None, ge=0, le=1)
    requires_contact: bool
    contact_available: bool
    product: str
    customer_reply: str
    query_summary: str
    next_action: Literal["reply", "collect", "route", "review"]


class Department(Input):
    name: str = Field(min_length=1, max_length=80)
    description: str = ""
    keywords: str = ""
    phone: str | None = None
    enabled: bool = True
    optin: bool = False
    fallback: int | None = None


class CapturePolicy(Input):
    enabled: bool = True
    instagram: bool = True
    messenger: bool = True
    timing: Literal[1, 2] = 1
    recognition: bool = True
    assign: bool = True
    retries: int = Field(default=1, ge=0, le=3)
    handover: bool = True
    instructions: dict[
        str, Literal["default", "model", "issue", "quantity", "city"]
    ] = Field(default_factory=dict, max_length=100)


class Config(Input):
    capture: CapturePolicy | None = None
    enabled: bool
    auto_comments: bool = False
    auto_dms: bool = False
    auto_hide: bool
    fallback: bool
    private: bool
    retention: int = Field(ge=1, le=3650)


class Publish(Input):
    intent: Literal["now", "schedule", ""] = ""
    facebook_reel: bool = False
    hold: bool = False
    accounts: list[int] = Field(min_length=1, max_length=20)
    product: int | None = None
    media: int | None = None
    additional: list[int] = Field(default_factory=list, max_length=9)
    tags: list[str] = Field(default_factory=list, max_length=100)
    visibility: Literal["private", "unlisted", "public"] = "private"
    caption: str = ""
    title: str = Field(default="", max_length=100)
    description: str = ""
    due: str = ""
    request: str = Field(default_factory=lambda: uuid4().hex, min_length=1)
