import re
import secrets
from typing import Literal
from urllib.parse import urlencode
from uuid import uuid4

from fastapi.responses import RedirectResponse

from app.core.config import BACKEND, BASE, DEMO, ORIGIN, env, reveal, seal
from app.integrations import sync
from app.integrations.social import (
    GOOGLE,
    GRAPH,
    InvalidToken,
    YT,
    ProviderError,
    Unknown,
    Wait,
    check,
    later,
    request,
)
from app.models import Account, Audit, User, now
from app.routes.api import DB, Change, admin, api, get
from app.schemas import Input
from app.services.security import add, require

states = {}


def redirect(p):
    return (
        (env("GOOGLE_REDIRECT_URI") or BACKEND + "/oauth/callback")
        if p == "YouTube"
        else BASE + "/oauth/callback"
    )


def google_channels(db, data):
    access = data["access_token"]
    result = request(
        "GET", YT + "channels", access, params=dict(part="snippet", mine="true")
    ).json()
    count = 0
    for ch in result.get("items", []):
        if env("YOUTUBE_CHANNEL_ID") and env("YOUTUBE_CHANNEL_ID") != ch["id"]:
            continue
        a = save(
            db,
            "YouTube",
            ch["id"],
            ch["snippet"]["title"],
            access,
            data.get("scope", ""),
            data.get("refresh_token", ""),
            later(data["expires_in"]),
        )
        sync.profile(a)
        if not a.poll_cursor:
            a.poll_cursor = now()
        count += 1
    require(
        count,
        "No authorized channel. Choose the channel owner or correct the optional channel filter.",
        409,
    )
    return {"count": count}


def page_account(db, p, page, scope):
    linked = page if p == "Facebook" else page.get("instagram_business_account")
    if not linked or not page.get("access_token"):
        return None
    match = env("INSTAGRAM_ACCOUNT_ID" if p == "Instagram" else "FACEBOOK_PAGE_ID")
    if match and linked["id"] != match:
        return None
    a = save(
        db,
        p,
        linked["id"],
        linked.get("username") or linked.get("name"),
        page["access_token"],
        scope,
    )
    a.page_id = page["id"]
    sync.profile(a)
    return a


def manual_token(db, p):
    if p == "YouTube":
        data = request(
            "POST",
            GOOGLE,
            data=dict(
                client_id=env("GOOGLE_CLIENT_ID"),
                client_secret=env("GOOGLE_CLIENT_SECRET"),
                grant_type="refresh_token",
                refresh_token=env("YOUTUBE_REFRESH_TOKEN"),
            ),
        ).json()
        data.setdefault("refresh_token", env("YOUTUBE_REFRESH_TOKEN"))
        return google_channels(db, data)
    key = (env("INSTAGRAM_ACCESS_TOKEN") if p == "Instagram" else None) or env(
        "FACEBOOK_PAGE_ACCESS_TOKEN"
    )
    fields = "id,name" + (
        ",instagram_business_account{id,username}" if p == "Instagram" else ""
    )
    page = request("GET", GRAPH + "me", key, params={"fields": fields}).json()
    if p == "Facebook" and not page.get("id"):
        raise ProviderError("Use a Page access token.")
    page["access_token"] = key
    a = page_account(db, p, page, "")
    require(
        a,
        "No matching Page or linked Professional account. Verify the selected assets.",
        409,
    )
    return {"id": a.id}


class Connect(Input):
    platform: Literal["Instagram", "Facebook", "WhatsApp", "YouTube"]


def save(
    db, p, external, name, access, permissions="", refresh="", expires="", avatar=""
):
    require(re.fullmatch(r"[a-zA-Z0-9_-]+", external), "Invalid account ID", 422)
    a = db.query(Account).filter_by(
        platform=p, external=external, demo=DEMO
    ).first() or Account(platform=p, external=external, demo=DEMO)
    a.name = name
    a.permissions = permissions
    a.token = seal(access)
    a.expires = expires
    a.status = "Connected"
    a.avatar = avatar
    if refresh:
        a.refresh = seal(refresh)
    add(db, a)
    db.add(Audit(action="Account connected", platform=p, detail=name))
    return a


@api.post("/accounts/connect")
def connect(d: Connect, u=admin, db=DB):
    p = d.platform
    if DEMO:
        require(
            not (
                env("GOOGLE_CLIENT_ID")
                if p == "YouTube"
                else env("WHATSAPP_ACCESS_TOKEN")
                if p == "WhatsApp"
                else env("META_APP_ID")
            ),
            "Credentials present. Start live mode to authorize accounts.",
            409,
        )
        a = save(db, p, "demo-" + uuid4().hex[:8], "Demo " + p, "", "Simulated only")
        return {"id": a.id}
    if p == "WhatsApp":
        number = env("WHATSAPP_PHONE_NUMBER_ID")
        access = env("WHATSAPP_ACCESS_TOKEN")
        require(number and access, "Configure WhatsApp Cloud credentials", 409)
        a = save(db, p, number, "WhatsApp Business", access, "Configured system user")
        check(a)
        return {"id": a.id}
    google = p == "YouTube"
    config = "" if google else (env("META_LOGIN_CONFIG_" + p.upper()) or "").strip()
    require(
        not config or (config.isascii() and config.isdigit()),
        "Invalid Business Login configuration ID",
        409,
    )
    key = env("GOOGLE_CLIENT_ID" if google else "META_APP_ID")
    require(
        key and env("GOOGLE_CLIENT_SECRET" if google else "META_APP_SECRET"),
        "Set OAuth client credentials",
        409,
    )
    if (
        google
        and env("YOUTUBE_REFRESH_TOKEN")
        or (
            not google
            and not config
            and (
                env("FACEBOOK_PAGE_ACCESS_TOKEN")
                or (p == "Instagram" and env("INSTAGRAM_ACCESS_TOKEN"))
            )
        )
    ):
        try:
            with db.begin_nested():
                return manual_token(db, p)
        except InvalidToken:
            # A stale saved token must not block a fresh consent flow.
            if google:
                raise
    require(
        google or BASE.startswith("https://"),
        "Start the webhook tunnel and set PUBLIC_WEBHOOK_URL before Meta OAuth.",
        409,
    )
    for k, entry in list(states.items()):
        if entry[2] < now():
            states.pop(k, None)
    state = secrets.token_urlsafe(32)
    states[state] = (u.session, p, later(600))
    params = dict(
        client_id=key,
        redirect_uri=redirect(p),
        state=state,
        response_type="code",
    )
    if google:
        url = "https://accounts.google.com/o/oauth2/v2/auth"
        params.update(
            scope=" ".join(sync.SCOPES[p]),
            access_type="offline",
            prompt="consent",
        )
    else:
        url = (
            "https://www.facebook.com/"
            + env("META_API_VERSION", "v27.0")
            + "/dialog/oauth"
        )
        if config:
            # Business Login manages grants in the Meta configuration.
            params.update(config_id=config)
        else:
            params.update(scope=",".join(sync.SCOPES[p]), auth_type="rerequest")
    return {"url": url + "?" + urlencode(params)}


@api.get("/oauth/callback")
def callback(state: str, code: str = "", error: str = "", db=DB):
    sess, p, expires = states.pop(state, ("", "", ""))
    require(
        sess
        and expires > now()
        and db.query(User)
        .filter_by(session=sess, role=1)
        .filter(User.expires > now())
        .first()
    )
    require(
        code and not error,
        "Authorization declined or blocked. Verify app roles, permissions and the exact redirect URI, then reconnect.",
        400,
    )
    args = dict(code=code, redirect_uri=redirect(p))
    if p == "YouTube":
        data = request(
            "POST",
            GOOGLE,
            data=dict(
                **args,
                client_id=env("GOOGLE_CLIENT_ID"),
                client_secret=env("GOOGLE_CLIENT_SECRET"),
                grant_type="authorization_code",
            ),
        ).json()
        google_channels(db, data)
    else:
        access = request(
            "GET",
            GRAPH + "oauth/access_token",
            params=dict(
                **args,
                client_id=env("META_APP_ID"),
                client_secret=env("META_APP_SECRET"),
            ),
        ).json()["access_token"]
        access = request(
            "GET",
            GRAPH + "oauth/access_token",
            params=dict(
                grant_type="fb_exchange_token",
                client_id=env("META_APP_ID"),
                client_secret=env("META_APP_SECRET"),
                fb_exchange_token=access,
            ),
        ).json()["access_token"]
        granted = request("GET", GRAPH + "me/permissions", access).json()["data"]
        scope = ", ".join(v["permission"] for v in granted if v["status"] == "granted")
        fields = "id,name,picture,access_token" + (
            ",instagram_business_account{id,username,profile_picture_url}"
            if p == "Instagram"
            else ""
        )
        params = dict(fields=fields, limit=100)
        count = 0
        for _ in range(10):
            response = request(
                "GET", GRAPH + "me/accounts", access, params=params
            ).json()
            for page in response["data"]:
                if page_account(db, p, page, scope):
                    count += 1
            paging = response.get("paging", {})
            cursor = paging.get("cursors", {}).get("after")
            if not cursor or not paging.get("next"):
                break
            params["after"] = cursor
        require(
            count,
            "No eligible accounts. Grant access to the Page and its linked Professional profile.",
            409,
        )
    return RedirectResponse(ORIGIN + "/#Connected%20Accounts", 303)


@api.post("/accounts/{id}")
def change_account(id: int, d: Change, u=admin, db=DB):
    a = get(db, Account, id)
    require(a.demo == DEMO)
    count = 0
    if d.action == "Disconnect":
        a.status = "Disconnected"
        a.token = a.refresh = a.error = a.permissions = ""
    elif d.action == "Reconnect":
        if not DEMO:
            return connect(Connect(platform=a.platform), u, db)
        a.status = "Connected"
    elif d.action in ("Test", "Refresh", "Sync Posts", "Sync Comments", "Subscribe"):
        require(a.status != "Disconnected", "Reconnect first", 409)
        if DEMO:
            require(
                d.action in ("Test", "Refresh"),
                "Live synchronization requires authorization.",
                409,
            )
            return {"status": "Simulation only"}
        profile_verified = False
        try:
            sync.profile(a)
            profile_verified = True
            if d.action == "Sync Posts":
                count = sync.posts(db, a)
            if d.action == "Sync Comments":
                count = sync.sync_comments(db, a)
            if d.action == "Subscribe":
                require(
                    a.platform in ("Instagram", "Facebook"),
                    "Only Meta accounts have webhooks",
                    422,
                )
                path = (a.page_id or a.external) + "/subscribed_apps"
                # Preserve Page fields when adding Messenger subscriptions.
                existing = (
                    request("GET", GRAPH + path, reveal(a.token)).json().get("data", [])
                )
                fields = {"feed"}
                if "pages_messaging" in sync.grants(a):
                    fields.add("messages")
                for item in existing:
                    if item.get("id") == env("META_APP_ID"):
                        fields.update(item.get("subscribed_fields", []))
                result = request(
                    "POST",
                    GRAPH + path,
                    reveal(a.token),
                    data={"subscribed_fields": ",".join(sorted(fields))},
                ).json()
                if not result.get("success"):
                    raise ProviderError(
                        "Verify the Page subscription in Meta Webhooks."
                    )
            a.synced = now()
            a.error = ""
        except (ProviderError, Unknown, Wait, KeyError, ValueError) as exc:
            a.error = (
                str(exc)
                if isinstance(exc, (ProviderError, Unknown, Wait))
                else "Incomplete provider data. Check token, requested fields and permissions."
            )
            if (
                d.action != "Subscribe"
                or not profile_verified
                or isinstance(exc, InvalidToken)
            ):
                a.status = "Needs attention"
            db.add(
                Audit(action=d.action + " failed", platform=a.platform, detail=a.error)
            )
            db.commit()
            raise ProviderError(a.error)
    else:
        require(False, "Invalid operation", 422)
    db.add(
        Audit(
            action=d.action, platform=a.platform, detail=f"{a.name} · {count} imported"
        )
    )
    return {"status": a.status, "imported": count, **sync.permissions(a)}
