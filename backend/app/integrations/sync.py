"""Read-only provider requests. Imported history never triggers customer actions."""

import logging
import hashlib
from datetime import UTC, datetime

from app.core.config import env, seal
from app.integrations import social as api
from app.models import (
    Account,
    Audit,
    Comment,
    Customer,
    Event,
    Message,
    Post,
    Processed,
    Publication,
    Thread,
    now,
)
from app.services.security import add

META_BASE = "pages_show_list pages_read_engagement pages_manage_metadata pages_read_user_content"
SCOPES = {
    "Instagram": (
        META_BASE
        + " instagram_basic instagram_content_publish instagram_manage_comments instagram_manage_messages"
    ).split(),
    "Facebook": (META_BASE + " pages_manage_posts pages_manage_engagement").split(),
    "YouTube": [
        "https://www.googleapis.com/auth/youtube." + name
        for name in ("force-ssl", "upload")
    ],
}


def grants(a):
    return set((a.permissions or "").replace(",", " ").split())


def permissions(a):
    granted = grants(a)
    missing = [p for p in SCOPES.get(a.platform, []) if p not in granted]
    mapping = {
        "Instagram": {
            "Media": "instagram_basic",
            "Publish & carousel": "instagram_content_publish",
            "Comments & moderation": "instagram_manage_comments",
            "DMs": "instagram_manage_messages",
            "Webhooks": "pages_manage_metadata",
        },
        "Facebook": {
            "Posts": "pages_read_engagement",
            "Publish": "pages_manage_posts",
            "Comments": "pages_read_user_content",
            "Moderation": "pages_manage_engagement",
            "Messenger": "pages_messaging",
            "Webhooks": "pages_manage_metadata",
        },
        "YouTube": {
            "Videos & comments": SCOPES["YouTube"][0],
            "Uploads": SCOPES["YouTube"][1],
        },
    }
    return dict(
        missing=missing,
        messengerUnavailable=a.platform == "Facebook"
        and "pages_messaging" not in granted,
        features=[
            k
            for k, v in mapping.get(a.platform, {}).items()
            if v in granted and a.status == "Connected"
        ],
    )


def timestamp(value):
    if value and str(value).isdigit():
        stamp = int(value)
        return datetime.fromtimestamp(
            stamp / 1000 if stamp > 10**11 else stamp, UTC
        ).isoformat()
    if not value:
        return now()
    return (
        datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC).isoformat()
    )


def pages(a, path, params, limit=None):
    google = a.platform == "YouTube"
    params = params.copy()
    for _ in range(limit or max(1, min(20, int(env("SYNC_PAGES", "3"))))):
        if google:
            res = api.request("GET", api.YT + path, api.token(a), params=params).json()
            yield from res["items"]
            if not res.get("nextPageToken"):
                return
            params["pageToken"] = res["nextPageToken"]
        else:
            res = api.graph(a, path, params=params)
            yield from res["data"]
            paging = res.get("paging", {})
            cursor = paging.get("cursors", {}).get("after")
            if not paging.get("next") or not cursor:
                return
            params["after"] = cursor


def profile(a):
    if a.demo:
        raise api.ProviderError("Demo account · no provider request")
    if a.platform == "Instagram":
        info = api.graph(
            a,
            a.external,
            params={
                "fields": "id,username,profile_picture_url,media_count,followers_count"
            },
        )
        name = info["username"]
        avatar = info.get("profile_picture_url", "")
        stats = {k: info[k] for k in ("media_count", "followers_count") if k in info}
    elif a.platform == "Facebook":
        info = api.graph(
            a, a.external, params={"fields": "id,name,picture.type(large)"}
        )
        name = info["name"]
        avatar = info.get("picture", {}).get("data", {}).get("url", "")
        stats = {}
    elif a.platform == "YouTube":
        channels = api.request(
            "GET",
            api.YT + "channels",
            api.token(a),
            params=dict(mine="true", part="snippet,statistics,contentDetails"),
        ).json()["items"]
        info = next((x for x in channels if x["id"] == a.external), None)
        if not info:
            raise api.ProviderError(
                "Channel unavailable. Reconnect with the correct owner."
            )
        name = info["snippet"]["title"]
        avatar = info["snippet"].get("thumbnails", {}).get("default", {}).get("url", "")
        stats = {
            **info.get("statistics", {}),
            "uploads": info["contentDetails"]["relatedPlaylists"]["uploads"],
        }
    else:
        api.check(a)
        return
    if str(info["id"]) != a.external:
        raise api.ProviderError("Account mismatch. Reconnect.")
    a.name = name
    a.avatar = avatar
    a.stats = stats
    if (
        a.platform in ("Instagram", "Facebook")
        and env("META_APP_ID")
        and env("META_APP_SECRET")
    ):
        data = api.request(
            "GET",
            api.GRAPH + "debug_token",
            env("META_APP_ID") + "|" + env("META_APP_SECRET"),
            params={"input_token": api.token(a)},
        ).json()["data"]
        if not data.get("is_valid") or str(data.get("app_id")) != env("META_APP_ID"):
            raise api.ProviderError("Invalid token for this Meta app. Reconnect.")
        if "scopes" in data:
            a.permissions = ", ".join(data["scopes"])
        times = [
            int(data.get(k) or 0) for k in ("expires_at", "data_access_expires_at")
        ]
        expires = min((v for v in times if v), default=0)
        a.expires = datetime.fromtimestamp(expires, UTC).isoformat() if expires else ""
    a.status = "Connected"
    a.error = ""
    a.synced = now()


def media(a, facebook_info=None):
    if a.platform == "Instagram":
        for v in pages(
            a,
            a.external + "/media",
            dict(fields="id,caption,media_type,permalink,timestamp", limit=50),
        ):
            yield v["id"], v.get("caption", ""), v.get("permalink", ""), v["timestamp"]
    elif a.platform == "Facebook":
        from app.services.facebook_publications import evidence

        try:
            feed = list(
                pages(
                    a,
                    a.external + "/posts",
                    dict(
                        fields="id,message,permalink_url,created_time,is_published,privacy,targeting,feed_targeting,attachments{target,type}",
                        limit=50,
                    ),
                )
            )
        except api.InvalidToken:
            raise
        except api.ProviderError:
            feed = pages(
                a,
                a.external + "/posts",
                dict(fields="id,message,permalink_url,created_time", limit=50),
            )
        for v in feed:
            if facebook_info is not None:
                facebook_info[v["id"]] = evidence(v)
            yield (
                v["id"],
                v.get("message", ""),
                v.get("permalink_url", ""),
                v["created_time"],
            )
    elif a.platform == "YouTube":
        for v in pages(
            a,
            "playlistItems",
            dict(
                part="snippet,contentDetails",
                playlistId=a.stats["uploads"],
                maxResults=50,
            ),
        ):
            key = v["contentDetails"]["videoId"]
            s = v["snippet"]
            yield (
                key,
                s["title"],
                "https://www.youtube.com/watch?v=" + key,
                v["contentDetails"].get("videoPublishedAt", s["publishedAt"]),
            )


def posts(db, a):
    count = 0
    info = {}
    for key, caption, url, stamp in media(a, info):
        row = db.query(Publication).filter_by(account=a.id, external=key).first()
        if not row:
            uid = hashlib.sha256(f"{a.id}:{key}".encode()).hexdigest()
            post = add(db, Post(caption=caption, request="import-" + uid))
            row = add(
                db,
                Publication(
                    account=a.id,
                    post=post.id,
                    external=key,
                    status="Published",
                    published=timestamp(stamp),
                    due=timestamp(stamp),
                ),
            )
            count += 1
        if url:
            row.url = url
        if key in info:
            row.facebook_evidence = info[key]
    return count


FB_FIELDS = "id,from{id,name,picture},message,created_time,parent{id},permalink_url,can_hide,can_comment,can_remove,is_hidden,comment_count"


def facebook_item(v, post, parent=""):
    who = v.get("from") or {}
    pic = ((who.get("picture") or {}).get("data") or {}).get("url", "")
    return dict(
        event=v["id"],
        post=post,
        text=v.get("message", ""),
        customer=who.get("id"),
        name=who.get("name", ""),
        time=timestamp(v.get("created_time")) if v.get("created_time") else "",
        hidden=v.get("is_hidden"),
        capabilities={
            k: v[k] for k in ("can_hide", "can_comment", "can_remove") if k in v
        },
        parent=(v.get("parent") or {}).get("id") or parent,
        permalink=v.get("permalink_url", ""),
        picture=pic
        if pic.startswith("https://") and "access_token" not in pic.lower()
        else "",
    )


def facebook_comments(a, post):
    # Each replies edge has its own cursor. Never follow raw paging URLs with tokens.
    seen = set()
    edges = [(post, "")]
    while edges:
        key, parent = edges.pop()
        for v in pages(a, key + "/comments", dict(fields=FB_FIELDS, limit=50)):
            if v["id"] in seen:
                continue
            seen.add(v["id"])
            yield facebook_item(v, post, parent)
            if v.get("comment_count", 0) > 0:
                edges.append((v["id"], v["id"]))


def comments(a, post):
    if a.platform == "Facebook":
        yield from facebook_comments(a, post)
        return
    ig = a.platform == "Instagram"
    fields = (
        "id,text,from,username,timestamp,hidden"
        if ig
        else "id,message,from,created_time,is_hidden,can_hide,can_remove"
    )
    for v in pages(a, post + "/comments", dict(fields=fields, limit=50)):
        who = v.get("from") or {}
        yield dict(
            event=v["id"],
            hidden=v.get("hidden" if ig else "is_hidden"),
            capabilities={k: v[k] for k in ("can_hide", "can_remove") if k in v},
            post=post,
            text=v.get("text" if ig else "message", ""),
            customer=who.get("id"),
            name=who.get("username") or who.get("name") or v.get("username", ""),
            time=timestamp(v.get("timestamp" if ig else "created_time")),
        )


def youtube_pages(a, path, **params):
    # A thread may be much older than its latest reply. Exhaust both cursors.
    seen = set()
    while True:
        response = api.request(
            "GET",
            api.YT + path,
            api.token(a),
            params=dict(
                params,
                part="snippet,replies" if path == "commentThreads" else "snippet",
                maxResults=100,
                textFormat="plainText",
            ),
        )
        data = response.json()
        logging.getLogger("uvicorn.error").info(
            "YouTube read operation=%s.list status=%d count=%d",
            path,
            response.status_code,
            len(data["items"]),
        )
        if hasattr(a, "_poll_pages"):
            a._poll_pages += 1
        yield from data["items"]
        cursor = data.get("nextPageToken")
        if not cursor:
            return
        if cursor in seen:
            raise api.ProviderError("YouTube returned a repeated pagination token.")
        seen.add(cursor)
        params["pageToken"] = cursor


def youtube(a):
    seen = set()
    for thread in youtube_pages(
        a,
        "commentThreads",
        allThreadsRelatedToChannelId=a.external,
        order="time",
        moderationStatus="published",
    ):
        info = thread["snippet"]
        top = info["topLevelComment"]
        root = top["id"]
        if not info.get("isPublic", True):
            continue

        def entries():
            yield top
            total = info.get("totalReplyCount", 0)
            if total:
                # Most small threads fit in the list response. Never rely on
                # a partial or inconsistent embedded page for reconciliation.
                inline = (thread.get("replies") or {}).get("comments") or []
                if len(inline) == total == len({v.get("id") for v in inline}) and all(
                    v.get("id") and v.get("snippet", {}).get("parentId") == root
                    for v in inline
                ):
                    yield from inline
                else:
                    yield from youtube_pages(a, "comments", parentId=root)

        for comment in entries():
            s = comment["snippet"]
            key = comment["id"]
            if (
                key in seen
                or (key != root and s.get("parentId") != root)
                or s.get("moderationStatus", "published") != "published"
            ):
                continue
            seen.add(key)
            uid = (s.get("authorChannelId") or {}).get("value", "")
            if uid == a.external:
                continue
            yield dict(
                event=key,
                post=s.get("videoId") or top["snippet"].get("videoId", ""),
                customer=uid,
                name=s.get("authorDisplayName", ""),
                text=s.get("textOriginal") or s.get("textDisplay", ""),
                time=timestamp(s["publishedAt"]),
                youtubeRoot=root,
                youtubeThread=thread.get("id") or root,
                canReply=info.get("canReply", True),
            )


def youtube_metadata(v):
    return dict(
        youtubeMissing=False,
        **{k: v[k] for k in ("youtubeRoot", "youtubeThread", "canReply") if k in v},
    )


def reconcile_youtube(db, account, items, start):
    # Only called after a complete, successful traversal of public threads.
    # A missing comment could be filtered, held or removed. Keep its history.
    seen = {v["event"] for v in items}
    known = (
        db.query(Message)
        .join(Event, Message.event == Event.id)
        .filter(
            Event.account == account.id,
            Message.sender == "Customer",
            Message.kind == "Comment",
            Message.created <= start,
            Message.external != "",
        )
    )
    for msg in known:
        if msg.external not in seen and not (msg.decision or {}).get("youtubeMissing"):
            msg.decision = {**(msg.decision or {}), "youtubeMissing": True}
            db.add(
                Audit(
                    action="Comment absent from public sync",
                    platform="YouTube",
                    detail=f"Message #{msg.id} · cause unknown. Local history retained.",
                )
            )


def facebook_metadata(v):
    return {
        k: v[k] for k in ("capabilities", "parent", "permalink", "picture") if k in v
    }


def page_reply(db, a, v):
    # Attach Page replies to their original event. Never create a customer for the Page.
    parent = (
        db.query(Event).filter_by(account=a.id, external=v.get("parent", "")).first()
    )
    if not parent:
        return
    src = db.query(Message).filter_by(event=parent.id, sender="Customer").first()
    if not src:
        return
    replies = db.query(Message).filter(
        Message.event == parent.id,
        Message.sender != "Customer",
        Message.kind == "Comment",
    )
    existing = replies.filter_by(external=v["event"]).first()
    if existing:
        # Keep local creation time for the audit trail, and display provider time.
        evidence = (existing.decision or {}).get("facebookReply")
        if evidence and evidence.get("hidden") != v.get("hidden"):
            existing.decision = {
                **existing.decision,
                "facebookReply": {
                    **evidence,
                    "hidden": v.get("hidden"),
                    "checked": now(),
                },
            }
        if existing.source_time != v["time"]:
            existing.source_time = v["time"]
        return
    if replies.filter(
        Message.status.in_(["Queued", "AI Generated", "Sending", "Review"])
    ).first():
        return
    add(
        db,
        Message(
            thread=src.thread,
            event=src.event,
            kind="Comment",
            sender="Page",
            body=seal(v["text"]),
            external=v["event"],
            source_time=v["time"],
            created=v["time"],
            status="Sent",
        ),
    )


def archive(db, a, v):
    from app.services.interaction_cutoff import accepts

    if not accepts(db, v.get("time")):
        return 0
    if a.platform == "Facebook":
        if v["customer"] == a.external:
            page_reply(db, a, v)
            return 0
        if (
            db.query(Message)
            .join(Event, Message.event == Event.id)
            .filter(
                Event.account == a.id,
                Message.sender != "Customer",
                Message.external == v["event"],
            )
            .first()
        ):
            return 0
    existing = db.query(Event).filter_by(account=a.id, external=v["event"]).first()
    if existing:
        msg = db.query(Message).filter_by(event=existing.id, sender="Customer").first()
        comment = db.query(Comment).filter_by(message=msg.id).first() if msg else None
        if msg and a.platform == "YouTube":
            meta = youtube_metadata(v)
            if any((msg.decision or {}).get(k) != val for k, val in meta.items()):
                msg.decision = {**(msg.decision or {}), **meta}
        if comment and comment.status not in ("Deleted", "Queued"):
            if a.platform == "Facebook":
                from app.integrations.facebook_public import enrich

                enrich(db, a, msg, v)
                meta = facebook_metadata(v)
                if not meta.get("picture"):
                    meta.pop("picture", None)
                if any((msg.decision or {}).get(k) != val for k, val in meta.items()):
                    msg.decision = {**(msg.decision or {}), **meta}
                if comment.post != v["post"]:
                    comment.post = v["post"]
                if msg.source_time != v["time"]:
                    msg.source_time = v["time"]
            if isinstance(v.get("hidden"), bool):
                visibility = "Hidden" if v["hidden"] else "Visible"
                if comment.visibility != visibility:
                    comment.visibility = visibility
                    if comment.status in ("Hidden", "Visible"):
                        comment.status = visibility
        return 0
    if (
        not v["text"]
        or v["customer"] == a.external
        or (v["customer"] and v["customer"] == a.page_id)
    ):
        return 0
    uid = v["customer"] or "unavailable-" + v["event"]
    if db.query(Account).filter_by(external=uid, demo=False).first():
        return 0
    c = db.query(Customer).filter_by(account=a.id, external=uid).first() or add(
        db, Customer(account=a.id, external=uid, name=v["name"] or "Unavailable")
    )
    th = db.query(Thread).filter_by(customer=c.id).first() or add(
        db,
        Thread(
            customer=c.id, status="Closed", last="Imported comment", updated=v["time"]
        ),
    )
    e = add(db, Event(account=a.id, external=v["event"], created=v["time"]))
    m = add(
        db,
        Message(
            thread=th.id,
            event=e.id,
            kind="Comment",
            sender="Customer",
            body=seal(v["text"]),
            external=v["event"],
            source_time=v["time"],
            created=v["time"],
            status="Imported",
            decision=youtube_metadata(v)
            if a.platform == "YouTube"
            else facebook_metadata(v),
        ),
    )
    pub = db.query(Publication).filter_by(account=a.id, external=v["post"]).first()
    from app.services.engagement import classify

    comment = add(
        db,
        Comment(
            message=m.id,
            post=v["post"],
            product=db.get(Post, pub.post).product if pub else None,
            category="Imported",
            visibility="Hidden" if v.get("hidden") else "Visible",
            action="No automatic action",
            created=v["time"],
        ),
    )
    classify(db, m, comment, use_model=a.platform == "Facebook")
    db.add(Processed(event=e.id, trace=[["import", "Read only"]]))
    return 1


def sync_comments(db, a):
    # A manual historical import must not claim new IDs before the live worker.
    def historical(v):
        if a.platform in ("Facebook", "YouTube") and not a.demo:
            from app.services import automation

            row = automation.channel(db, a, "Comment")
            if (
                row
                and (row.enabled or row.test_text == automation.FIRST_ELIGIBLE)
                and v.get("time")
                and v["time"] >= max(row.since, api.later(-3600))
                and not db.query(Event)
                .filter_by(account=a.id, external=v["event"])
                .first()
            ):
                return 0
        return archive(db, a, v)

    if a.platform == "YouTube":
        return sum(historical(v) for v in youtube(a))
    if a.platform == "Facebook":
        posts(db, a)
    pub = (
        db.query(Publication)
        .filter_by(account=a.id, status="Published")
        .order_by(Publication.published.desc())
        .limit(25)
        .all()
    )
    if not pub:
        posts(db, a)
        pub = (
            db.query(Publication)
            .filter_by(account=a.id, status="Published")
            .order_by(Publication.published.desc())
            .limit(25)
            .all()
        )
    return sum(historical(v) for row in pub for v in comments(a, row.external))
