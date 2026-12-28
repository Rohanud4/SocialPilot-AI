import logging
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import httpx

from app.core.config import DEMO, MEDIA, MEDIA_BASE, approved, env, reveal, seal
from app.models import (
    Account,
    Comment,
    Customer,
    Dept,
    Lead,
    Media,
    Message,
    Post,
    Thread,
)
from app.services.notification import delivery_error
from app.services.security import digest, public_contact_request, public_number

IG_MAX_CHECKS = 12
GRAPH = "https://graph.facebook.com/" + env("META_API_VERSION", "v27.0") + "/"
YT = "https://www.googleapis.com/youtube/v3/"
GOOGLE = "https://oauth2.googleapis.com/token"


class ProviderError(Exception):
    pass


class YouTubeSourceUnavailable(ProviderError):
    """A missing customer comment is an item-level stop, not a channel failure."""


class InvalidToken(ProviderError):
    pass


class Wait(Exception):
    retry_after = 0


def youtube_limit(response):
    from email.utils import parsedate_to_datetime

    value = response.headers.get("Retry-After", "")
    error = Wait("YouTube rate limit")
    try:
        error.retry_after = max(
            0,
            int(value)
            if value.isdigit()
            else int((parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds())
            + 1,
        )
    except (TypeError, ValueError, OverflowError):
        error.retry_after = 60
    return error


class Unknown(Exception):
    pass


def later(seconds):
    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat()


def safe_reason(value):
    # Do not log provider bodies, session URLs, submitted text or credentials.
    if not isinstance(value, str) or re.search(
        r"(?i)token|secret|password|authorization|signature|https?:|bearer|api.key|oauth|[a-z0-9_-]{24,}",
        value,
    ):
        return ""
    return " ".join(value.split())[:220]


def request(method, url, token="", *, response_observer=None, **options):
    headers = options.pop("headers", {})
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        r = httpx.request(method, url, headers=headers, timeout=90, **options)
    except httpx.ConnectError:
        raise Wait("Connection failed")
    except httpx.HTTPError:
        if method == "GET" and url.startswith(YT):
            raise Wait("YouTube read interrupted") from None
        raise Unknown("Transport interrupted")
    if response_observer is not None:
        response_observer(r)
    if url.startswith(GRAPH) and (
        method == "DELETE"
        or method == "POST"
        and (
            url.endswith("/messages")
            or "hide" in (options.get("data") or {})
            or "is_hidden" in (options.get("data") or {})
        )
    ):
        logging.getLogger("uvicorn.error").info(
            "Meta operation=%s HTTP=%d",
            "private message"
            if url.endswith("/messages")
            else "delete"
            if method == "DELETE"
            else "visibility",
            r.status_code,
        )
    if method == "POST" and (
        url.endswith(("/comments", "/replies", "/comments/setModerationStatus"))
        or "hide" in (options.get("data") or {})
        or "is_hidden" in (options.get("data") or {})
    ):
        logging.getLogger("uvicorn.error").info(
            "Engagement write provider=%s status=%d operation=%s",
            "YouTube" if url.startswith(YT) else "Meta",
            r.status_code,
            (
                "comments.setModerationStatus"
                if url.endswith("/comments/setModerationStatus")
                else "comments.insert"
            )
            if url.startswith(YT)
            else "engagement",
        )
    if (
        method == "GET"
        and url == YT + "comments"
        and "id" in (options.get("params") or {})
        and r.status_code == 404
    ):
        raise YouTubeSourceUnavailable("YouTube no longer returns this comment.")
    if r.status_code == 429:
        if url.startswith(YT):
            raise youtube_limit(r)
        if method == "GET" and url.startswith(GRAPH):
            limited = Wait("Meta rate limit")
            limited.retry_after = youtube_limit(r).retry_after
            raise limited
        raise Wait("Provider rate limit")
    if r.status_code >= 500:
        if method == "GET" and url.startswith(YT):
            raise Wait("YouTube read unavailable")
        raise Unknown("Provider server error")
    if r.is_error:
        try:
            obj = r.json()["error"]
            code = obj.get("code") if isinstance(obj, dict) else obj
            reason = (
                (obj.get("errors") or [{}])[0].get("reason", "")
                if isinstance(obj, dict)
                else ""
            )
        except Exception:
            code = reason = ""
        if (
            isinstance(code, int)
            and code != 190
            and (
                url.endswith(("/videos", "/video_reels", "/media", "/media_publish"))
                or url.startswith(
                    (
                        "https://rupload.facebook.com/",
                        "https://www.googleapis.com/upload/",
                        "https://youtube.googleapis.com/upload/",
                    )
                )
            )
        ):
            detail = safe_reason(obj.get("error_user_msg") or obj.get("message"))
            if detail:
                message = f"Provider {code} · {detail}"
                if code in (4, 17, 32, 613, 80002) or reason in (
                    "rateLimitExceeded",
                    "userRateLimitExceeded",
                ):
                    raise Wait(message)
                raise ProviderError(message)
        if code in (4, 17, 32, 613, 80002) or reason in (
            "rateLimitExceeded",
            "userRateLimitExceeded",
        ):
            if url.startswith(YT):
                raise youtube_limit(r)
            raise Wait("Rate limit. Wait for the provider window to reset.")
        if reason in ("quotaExceeded", "dailyLimitExceeded"):
            raise ProviderError(
                "YouTube quota exhausted. Check Google Cloud quotas and retry after reset."
            )
        if url == GRAPH + (env("WHATSAPP_PHONE_NUMBER_ID") or "") + "/messages":
            raise ProviderError(
                "WhatsApp rejected the request · " + delivery_error(code)
            )
        if code in (190, "invalid_grant") or r.status_code == 401:
            raise InvalidToken("Invalid or expired token. Reconnect the account.")
        if code in ("invalid_client", "redirect_uri_mismatch"):
            raise ProviderError(
                "Check OAuth client credentials and registered callback URL."
            )
        if code in (10, 200) or r.status_code == 403:
            raise ProviderError(
                "Provider reported missing permission or access. Check app roles, granted scopes and App Review, then reconnect."
            )
        if (
            url.startswith(GRAPH)
            and url.endswith("/messages")
            and isinstance(code, int)
        ):
            raise ProviderError(
                f"Meta messaging rejected the request (code {code}). Check recipient eligibility and private reply limits."
            )
        if code == 100:
            raise ProviderError(
                "Meta rejected a parameter. Check the account ID, media format and API version."
            )
        raise ProviderError(
            f"Provider HTTP {r.status_code}. Check account access, parameters and media requirements."
        )
    return r


def token(a):
    if not a or a.status == "Disconnected":
        raise ProviderError("Account disconnected")
    if a.platform == "WhatsApp" and a.external == env("WHATSAPP_PHONE_NUMBER_ID") and env("WHATSAPP_ACCESS_TOKEN"):
        return env("WHATSAPP_ACCESS_TOKEN")
    if a.expires and a.expires <= later(90):
        if a.platform != "YouTube" or not a.refresh:
            raise ProviderError("Token expired · reconnect")
        data = request(
            "POST",
            GOOGLE,
            data=dict(
                client_id=env("GOOGLE_CLIENT_ID"),
                client_secret=env("GOOGLE_CLIENT_SECRET"),
                refresh_token=reveal(a.refresh),
                grant_type="refresh_token",
            ),
        ).json()
        if data.get("refresh_token"):
            a.refresh = seal(data["refresh_token"])
        if data.get("scope"):
            a.permissions = data["scope"]
        a.token = seal(data["access_token"])
        a.expires = later(data["expires_in"])
    if not a.token:
        raise ProviderError("Missing token")
    return reveal(a.token)


def graph(a, path, method="GET", **kwargs):
    return request(method, GRAPH + path, token(a), **kwargs).json()


def check(a):
    if a.demo:
        return "Simulated"
    if a.platform == "YouTube":
        ids = request(
            "GET", YT + "channels", token(a), params={"part": "id", "mine": "true"}
        ).json()["items"]
        if not any(i["id"] == a.external for i in ids):
            raise ProviderError("Channel mismatch")
    else:
        graph(a, a.external, params={"fields": "id"})
    return "Verified"


def release_snapshot(db):
    if (
        db.info.get("dispatch")
        and db.get_bind().dialect.name == "sqlite"
        and db.in_transaction()
    ):
        db.commit()


def instagram_source_url(item, reel=False):
    expires = int(datetime.now().timestamp()) + 7200
    sig = digest(("reel:" if reel else "") + item.file + str(expires))
    return f"{MEDIA_BASE}/assets/{item.file}?expires={expires}&sig={sig}" + (
        "&reel=true" if reel else ""
    )


def check_instagram_source(item, url, reel=False):
    # Compare a bounded prefix with the actual upload. A tunnel error page
    # or a redirect to sign-in must never be sent to the media container API.
    path = MEDIA / item.file
    if reel:
        from app.services.reel_source import prepare

        try:
            path = prepare(item.file)
        except (OSError, ValueError, IndexError, RuntimeError):
            raise ProviderError(
                "Could not prepare the Instagram Reel. Check storage and use an H.264 or HEVC MP4 with AAC audio."
            ) from None
    if not path.is_file():
        raise ProviderError("Instagram source is missing. Upload the file again.")
    with path.open("rb") as src:
        prefix = src.read(16)
    size = path.stat().st_size
    expected = "video/mp4" if item.kind == "video" else "image/jpeg"
    if not url.startswith("https://"):
        raise ProviderError("Instagram requires a public HTTPS media origin.")
    try:
        with httpx.stream(
            "GET",
            url,
            headers={"Range": "bytes=0-15", "Accept-Encoding": "identity"},
            trust_env=False,
            timeout=httpx.Timeout(15, connect=7),
        ) as probe:
            if probe.status_code not in (200, 206):
                raise ProviderError(
                    f"Instagram media check returned HTTP {probe.status_code}. Check PUBLIC_MEDIA_URL and signed asset access."
                )
            partial = probe.status_code == 206
            if (
                probe.headers.get("content-type", "").split(";")[0].lower() != expected
                or (
                    partial
                    and probe.headers.get("content-range") != f"bytes 0-15/{size}"
                )
                or (not partial and probe.headers.get("content-length") != str(size))
                or len(prefix) != 16
                or next(probe.iter_bytes(chunk_size=16), b"") != prefix
            ):
                raise ProviderError(
                    "Instagram media check failed. The gateway returned the wrong type, size or file."
                )
    except httpx.TimeoutException:
        raise ProviderError(
            "Instagram media check timed out. Verify PUBLIC_MEDIA_URL before retrying."
        ) from None
    except httpx.HTTPError:
        raise ProviderError(
            "Instagram media gateway unreachable. Check PUBLIC_MEDIA_URL and tunnel health before retrying."
        ) from None


def instagram_container_ready(a, container):
    try:
        result = graph(a, container, params={"fields": "status_code,status"})
    except Unknown:
        raise Wait(
            "Waiting for Instagram container status. No new upload required."
        ) from None
    status = result.get("status_code")
    if status == "FINISHED":
        return
    if status == "IN_PROGRESS":
        raise Wait("Instagram is processing the media. Waiting for FINISHED.")
    if status == "PUBLISHED":
        raise Unknown(
            "Already published by Instagram. Verify the permalink without resending."
        )
    if status == "EXPIRED":
        raise ProviderError(
            "Instagram container expired. Verify the original post before creating a new submission."
        )
    if status == "ERROR":
        reason = safe_reason(result.get("status"))
        raise ProviderError(
            "Instagram processing failed. "
            + (reason or "Check the media format and source access.")
        )
    raise Unknown("Instagram returned no recognizable container state.")


def publish(db, p, checkpoint=None):
    def stage(value):
        if checkpoint:
            checkpoint(value)

    a = db.get(Account, p.account)
    post = db.get(Post, p.post)
    if a.status != "Connected":
        raise ProviderError("Disconnected")
    if DEMO:
        return "demo-" + str(p.id)
    if p.external:
        return p.external
    media = db.get(Media, post.media) if post.media else None
    release_snapshot(db)
    cap = post.caption
    if a.platform == "Facebook":
        stage("Uploading" if media else "Publishing")
        if p.facebook_reel:
            return facebook_reel(a, p, MEDIA / media.file, cap, stage)
        if not media:
            return graph(a, a.external + "/feed", "POST", data={"message": cap})["id"]
        photo = media.kind == "image"
        with (MEDIA / media.file).open("rb") as f:
            data = graph(
                a,
                a.external + ("/photos" if photo else "/videos"),
                "POST",
                data={("caption" if photo else "description"): cap},
                files={"source": (media.file, f)},
            )
        return (data.get("post_id") or data["id"]) if photo else data["id"]
    if a.platform == "Instagram":
        items = [media] + [db.get(Media, i) for i in post.additional or []]
        release_snapshot(db)

        def source(item, child=False):
            reel = item.kind == "video" and not child
            url = instagram_source_url(item, reel)
            if checkpoint:
                check_instagram_source(item, url, reel)
            data = (
                {"image_url": url}
                if item.kind == "image"
                else {"media_type": "VIDEO" if child else "REELS", "video_url": url}
            )
            if child:
                data["is_carousel_item"] = "true"
            return data

        stage("Processing" if p.container else "Uploading")
        if not p.container:
            if len(items) > 1:
                for item in items[len(p.children or []) :]:
                    child = graph(
                        a, a.external + "/media", "POST", data=source(item, True)
                    )["id"]
                    p.children = [*(p.children or []), child]
                    stage("Uploading")
                for child in p.children:
                    instagram_container_ready(a, child)
                fields = {"media_type": "CAROUSEL", "children": ",".join(p.children)}
            else:
                fields = source(media)
            p.container = graph(
                a, a.external + "/media", "POST", data={"caption": cap, **fields}
            )["id"]
            stage("Processing")
            raise Wait("Instagram is processing the media.")
        instagram_container_ready(a, p.container)
        stage("Publishing")
        result = graph(
            a, a.external + "/media_publish", "POST", data={"creation_id": p.container}
        )
        if not result.get("id"):
            raise Unknown("Instagram did not return a media ID.")
        return result["id"]
    if a.platform != "YouTube" or media.kind != "video":
        raise ProviderError("Video required")
    stage("Uploading")
    return youtube_upload(a, p, post, MEDIA / media.file, stage)


def facebook_reel(a, p, path, description, stage):
    endpoint = a.external + "/video_reels"
    if not p.container:
        start = graph(a, endpoint, "POST", data={"upload_phase": "start"})
        p.container = str(start["video_id"])
        p.upload_session = seal(start["upload_url"])
        stage("Uploading")
    if not p.upload_session:
        # A previous attempt crossed the finalization checkpoint. Never send
        # another finish request, even if the original response was lost.
        result = graph(a, p.container, params={"fields": "id,status"})
        phase = (result.get("status") or {}).get("publishing_phase") or {}
        if str(result.get("id")) == p.container and (
            phase.get("publish_status") == "published"
            or phase.get("status") in ("in_progress", "complete")
        ):
            return p.container
        raise Unknown(
            "Check the existing Reel in Meta Business Suite before resubmitting."
        )
    if p.upload_session:
        url = reveal(p.upload_session)
        if not url.startswith("https://rupload.facebook.com/video-upload/"):
            raise ProviderError("Unexpected Facebook upload endpoint.")
        with path.open("rb") as f:
            result = request(
                "POST",
                url,
                headers={
                    "Authorization": "OAuth " + token(a),
                    "offset": "0",
                    "file_size": str(path.stat().st_size),
                    "Content-Type": "application/octet-stream",
                },
                content=f,
            ).json()
        if not result.get("success"):
            raise ProviderError("Facebook did not accept the Reel transfer.")
        p.upload_session = ""
    stage("Publishing")
    result = graph(
        a,
        endpoint,
        "POST",
        data={
            "upload_phase": "finish",
            "video_state": "PUBLISHED",
            "video_id": p.container,
            "description": description,
        },
    )
    if not result.get("success"):
        raise Unknown("Check the Facebook Reel before retrying.")
    return p.container


def youtube_upload(a, p, post, path, stage):
    size = path.stat().st_size
    offset = 0
    resume = bool(p.upload_session)
    if not resume:
        session = request(
            "POST",
            "https://www.googleapis.com/upload/youtube/v3/videos",
            token(a),
            params={"part": "snippet,status", "uploadType": "resumable"},
            headers={
                "X-Upload-Content-Type": "video/mp4",
                "X-Upload-Content-Length": str(size),
            },
            json={
                "snippet": {
                    "title": post.title,
                    "description": post.description or post.caption,
                    "tags": post.tags or [],
                },
                "status": {"privacyStatus": post.visibility or "private"},
            },
        ).headers["location"]
    else:
        session = reveal(p.upload_session)
    if not session.startswith(
        ("https://www.googleapis.com/", "https://youtube.googleapis.com/")
    ):
        raise ProviderError("Unrecognized upload endpoint")
    p.upload_session = seal(session)
    stage("Uploading")
    with path.open("rb") as f:
        while offset < size:
            if resume:
                data = b""
                content_range = f"bytes */{size}"
            else:
                f.seek(offset)
                data = f.read(8 * 1024 * 1024)
                if not data:
                    raise ProviderError("Video file changed during upload.")
                content_range = f"bytes {offset}-{offset + len(data) - 1}/{size}"
            try:
                r = request(
                    "PUT",
                    session,
                    token(a),
                    content=data,
                    headers={
                        "Content-Type": "video/mp4",
                        "Content-Length": str(len(data)),
                        "Content-Range": content_range,
                    },
                )
            except Unknown:
                raise Wait(
                    "YouTube transfer interrupted. Checking the same upload session."
                )
            if r.status_code in (200, 201):
                return r.json()["id"]
            if r.status_code != 308:
                raise Unknown("YouTube did not confirm the transfer.")
            match = re.fullmatch(r"bytes=0-(\d+)", r.headers.get("range", ""))
            cursor = int(match[1]) + 1 if match else 0
            if cursor >= size or (not resume and cursor <= offset):
                raise Wait("Waiting for YouTube to acknowledge the upload.")
            resume = False
            offset = cursor
    raise Wait("Waiting for YouTube upload confirmation.")


def confirm_video(a, p, post):
    """Only provider readbacks can complete a live video job."""
    if a.platform == "YouTube":
        items = (
            request(
                "GET",
                YT + "videos",
                token(a),
                params={"part": "status,processingDetails", "id": p.external},
            )
            .json()
            .get("items", [])
        )
        if not items or items[0].get("id") != p.external:
            raise Wait("Waiting for YouTube video metadata.")
        status = items[0].get("status", {})
        state = status.get("uploadStatus")
        processing = items[0].get("processingDetails", {}).get("processingStatus")
        if state in ("rejected", "failed", "deleted") or processing in (
            "failed",
            "terminated",
        ):
            reason = safe_reason(
                status.get("rejectionReason") or status.get("failureReason")
            )
            raise ProviderError("YouTube processing failed. " + reason)
        if state != "processed" or processing not in (None, "succeeded"):
            raise Wait("YouTube is processing the video.")
        visibility = status.get("privacyStatus")
        if visibility != post.visibility:
            raise ProviderError(
                f"YouTube reports {safe_reason(visibility) or 'unknown'} visibility instead of {post.visibility}. Check channel or API restrictions in Studio. Retry checks this same video."
            )
        return "https://www.youtube.com/watch?v=" + p.external
    if a.platform == "Instagram":
        result = graph(a, p.external, params={"fields": "id,permalink"})
        if str(result.get("id")) != p.external or not result.get("permalink"):
            raise Wait("Waiting for Instagram to confirm the permalink.")
        return result["permalink"]
    result = graph(
        a, p.external, params={"fields": "id,status,permalink_url,published,privacy"}
    )
    from app.services.facebook_publications import evidence

    p.facebook_evidence = evidence(result)
    status = result.get("status") or {}
    phase = status.get("publishing_phase") or {}
    if status.get("video_status") in ("expired", "error", "upload_failed") or any(
        (status.get(k) or {}).get("status") == "error"
        for k in ("processing_phase", "publishing_phase", "uploading_phase")
    ):
        raise ProviderError(
            "Facebook reported a video processing or publishing error. Check the video in Meta Business Suite."
        )
    if (
        str(result.get("id")) != p.external
        or phase.get("publish_status") != "published"
        or result.get("published") is not True
        or status.get("video_status") != "ready"
        or any(
            (status.get(k) or {}).get("status") not in (None, "complete")
            for k in ("processing_phase", "publishing_phase", "uploading_phase")
        )
    ):
        raise Wait("Waiting for Facebook to confirm publication.")
    url = result.get("permalink_url") or (
        "https://www.facebook.com/" + a.external + "/videos/" + p.external + "/"
    )
    return "https://www.facebook.com" + url if url.startswith("/") else url


def facebook_target(db, a, src, action):
    """Revalidate the Page, comment and capabilities at dispatch, including imported IDs."""
    from app.integrations.sync import pages

    post = db.query(Comment).filter_by(message=src.id).one().post
    own = {x.external for x in db.query(Account).filter_by(demo=False)}
    release_snapshot(db)
    if graph(a, "me", params={"fields": "id"}).get("id") != a.external:
        raise ProviderError("The Facebook token belongs to another Page.")
    if not re.fullmatch(r"[0-9]+(?:_[0-9]+)?", post):
        raise ProviderError("Invalid Facebook post. Sync comments.")
    owner = graph(a, post, params={"fields": "id,from"})
    if (owner.get("from") or {}).get("id") != a.external:
        raise ProviderError("Cannot verify ownership of the Facebook post.")
    node = graph(
        a,
        src.external,
        params={
            "fields": "id,message,from,parent,permalink_url,can_comment,can_hide,can_remove,is_hidden,comment_count"
        },
    )
    author = (node.get("from") or {}).get("id")
    if (
        node.get("id") != src.external
        or author in own
        or (author and author == a.page_id)
    ):
        raise ProviderError("Facebook could not confirm an external comment.")
    if node.get("message") != reveal(src.body):
        raise ProviderError(
            "Facebook comment changed. Review the current text before acting."
        )
    parent = (node.get("parent") or {}).get("id")
    if (not parent and not src.external.startswith(post.split("_")[-1] + "_")) or (
        parent and not author
    ):
        raise ProviderError(
            "Cannot verify the parent of this anonymous Facebook comment."
        )
    if (
        action == "Reply"
        and (src.decision or {}).get("public_target")
        and (
            node.get("is_hidden") is not False
            or node.get("can_hide") is not True
            or parent
        )
    ):
        raise ProviderError("Facebook comment visibility or ownership changed.")
    if action == "Reply":
        if node.get("can_comment") is not True:
            raise ProviderError("Facebook has disabled replies for this comment.")
        if node.get("comment_count", 0):
            for child in pages(
                a, src.external + "/comments", dict(fields="id,from", limit=100)
            ):
                sender = (child.get("from") or {}).get("id")
                if not sender or sender in own:
                    raise ProviderError(
                        "Existing or unidentified reply. Check the Facebook conversation first."
                    )
    elif action == "Hide" and (
        node.get("can_hide") is not True or node.get("is_hidden") is not False
    ):
        raise ProviderError(
            "Facebook does not permit hiding this comment in its current state."
        )
    elif action == "Restore" and node.get("is_hidden") is not True:
        raise ProviderError("The Facebook comment is no longer hidden. Sync comments.")
    elif action == "Delete" and (not author or node.get("can_remove") is not True):
        raise ProviderError("Comment deletion unavailable.")
    return node


def reply(db, m):
    t = db.get(Thread, m.thread)
    c = db.get(Customer, t.customer)
    a = db.get(Account, c.account)
    src = db.query(Message).filter_by(event=m.event, sender="Customer").one()
    from app.services import engagement as eng

    blocked = eng.unavailable(db, src, m.kind)
    if a.platform == "YouTube" and (src.decision or {}).get("youtubeMissing"):
        raise YouTubeSourceUnavailable(
            "YouTube no longer returns this source comment. No reply sent."
        )
    if blocked:
        raise ProviderError(blocked)
    if m.sender == "AI" and (m.decision or {}).get("contactPrompt"):
        from app.models import Settings
        from app.services.capture import allowed

        if not allowed(db.get(Settings, 1), a.platform) or c.consent == "no":
            raise ProviderError("Private contact collection paused or declined.")
    if m.sender == "AI":
        reason = eng.automatic_block(db, src, m.kind)
        if reason:
            raise ProviderError(reason)
    release_snapshot(db)
    body = reveal(m.body)
    if m.kind == "Comment" and (
        public_contact_request(body)
        or (a.platform in ("Instagram", "Facebook") and public_number(body))
    ):
        raise ProviderError(
            "Do not request phone numbers in public comments. Invite a private DM."
        )
    external = quote(src.external, safe="")
    if a.platform == "YouTube":
        if public_number(body):
            raise ProviderError(
                "Phone numbers cannot be posted in public YouTube replies."
            )
        root = (src.decision or {}).get("youtubeRoot") or src.external
        if root != src.external or public_number(reveal(src.body)):
            # Disappearing or retracted replies must not trigger a new public message.
            check = request(
                "GET",
                YT + "comments",
                token(a),
                params={"part": "snippet", "id": src.external},
            ).json()
            if not any(
                v.get("id") == src.external
                and (v["snippet"].get("parentId") or v["id"]) == root
                and v["snippet"].get("authorChannelId", {}).get("value") == c.external
                and v["snippet"].get("moderationStatus", "published") == "published"
                for v in check.get("items", [])
            ):
                raise YouTubeSourceUnavailable(
                    "YouTube no longer confirms the source comment and author. No reply sent."
                )
        return request(
            "POST",
            YT + "comments",
            token(a),
            params={"part": "snippet"},
            json={"snippet": {"parentId": root, "textOriginal": body}},
        ).json()["id"]
    if m.kind == "Comment":
        if a.platform == "Facebook":
            facebook_target(db, a, src, "Reply")
        return graph(
            a,
            external + ("/comments" if a.platform == "Facebook" else "/replies"),
            "POST",
            data={"message": body},
        )["id"]
    private = m.kind == "Private reply"
    if not src.source_time or src.source_time < later(-86400 * (7 if private else 1)):
        raise ProviderError("Messaging window expired")
    if (
        a.platform == "Facebook"
        and "pages_messaging" not in (a.permissions or "").replace(",", " ").split()
    ):
        raise ProviderError(
            "Messenger requires the optional pages_messaging permission."
        )
    if (
        private
        and db.query(Message)
        .filter(
            Message.event == src.event,
            Message.kind == m.kind,
            Message.id != m.id,
            (Message.external != "")
            | Message.status.in_(("Sending", "Review", "Sent", "Delivery Verified")),
        )
        .first()
    ):
        raise ProviderError(
            "Existing or uncertain private reply. Review before sending."
        )
    release_snapshot(db)
    recipient = {"comment_id": src.external} if private else {"id": c.external}
    return graph(
        a,
        (a.page_id or a.external) + "/messages",
        "POST",
        json={"recipient": recipient, "message": {"text": body}},
    )["message_id"]


def comment_present(a, path, target):
    params = {"fields": "id", "limit": 100}
    seen = set()
    for _ in range(50):
        data = graph(a, path, params=params)
        if not isinstance(data.get("data"), list):
            break
        if any(item.get("id") == target for item in data["data"]):
            return True
        paging = data.get("paging") or {}
        if not paging.get("next"):
            return False
        cursor = (paging.get("cursors") or {}).get("after")
        if not cursor or cursor in seen:
            break
        seen.add(cursor)
        params["after"] = cursor
    raise ProviderError("Incomplete comment listing. Check Meta manually.")


def moderate(db, r, c):
    if DEMO:
        return "Simulated " + r.action
    m = db.get(Message, c.message)
    a = db.get(Account, db.get(Customer, db.get(Thread, m.thread).customer).account)
    key = quote(m.external, safe="")
    from app.services.engagement import unavailable, deletion_block

    if r.action == "Delete" and a.platform != "YouTube":
        if (
            not r.authorized
            or not approved("moderate")
            or a.platform not in ("Instagram", "Facebook")
        ):
            raise ProviderError("Explicit Meta deletion approval required.")
        if r.actor == "Violation policy":
            from app.models import CommentCase
            from app.services.engagement import violation_delete_allowed

            case = db.query(CommentCase).filter_by(comment=c.id).first()
            dm = (
                db.get(Message, case.private_message)
                if case and case.private_message
                else None
            )
            if not dm or not violation_delete_allowed(db, c, m, case, dm):
                raise ProviderError(
                    "Automatic deletion eligibility changed. Review manually."
                )
        else:
            reason = deletion_block(db, c, m)
            if reason:
                raise ProviderError(reason)
    blocked = unavailable(db, m, "Comment", moderation=True)
    if not blocked and a.platform == "Facebook":
        node = facebook_target(db, a, m, r.action)
    if blocked:
        raise ProviderError(blocked)
    release_snapshot(db)
    if a.platform == "YouTube":
        if (
            not r.authorized
            or r.action not in ("Hide", "Restore")
            or env("ALLOW_MANUAL_MODERATION", "false").lower() != "true"
        ):
            raise ProviderError(
                "YouTube allows only explicitly authorized manual hold or release here."
            )
        response = request(
            "POST",
            YT + "comments/setModerationStatus",
            token(a),
            params={
                "id": key,
                "moderationStatus": "published"
                if r.action == "Restore"
                else "heldForReview",
            },
        )
        if response.status_code != 204:
            raise Unknown("Unconfirmed moderation")
    elif r.action == "Delete":
        if c.visibility == "Deleted" or c.status == "Deleted":
            raise ProviderError("Already deleted.")
        if a.platform == "Instagram":
            node = graph(
                a, key, params={"fields": "id,parent_id,media,hidden,text,from"}
            )
            if not c.post or (node.get("media") or {}).get("id") != c.post:
                raise ProviderError("Cannot verify Instagram media for deletion.")
            parent = node.get("parent_id")
            owner = graph(a, quote(c.post, safe=""), params={"fields": "id,owner"})
            if (
                owner.get("id") != c.post
                or (owner.get("owner") or {}).get("id") != a.external
            ):
                raise ProviderError("Cannot confirm Instagram media ownership.")
        else:
            parent = (node.get("parent") or {}).get("id")
        author = (node.get("from") or {}).get("id")
        customer = db.get(Customer, db.get(Thread, m.thread).customer)
        if (
            not author
            or author != customer.external
            or author in (a.external, a.page_id)
            or node.get("id") != m.external
            or node.get("text" if a.platform == "Instagram" else "message")
            != reveal(m.body)
        ):
            raise ProviderError(
                "Comment changed or author mismatch. Review before deletion."
            )
        # Hidden comments are absent from some Meta edges even while directly readable.
        edge = quote(parent or c.post, safe="") + (
            "/replies" if parent and a.platform == "Instagram" else "/comments"
        )
        hidden = node.get("hidden" if a.platform == "Instagram" else "is_hidden")
        if hidden is not True and not comment_present(a, edge, m.external):
            raise ProviderError("Comment absent before deletion. Check Meta.")
        release_snapshot(db)

        def record_delete_response(response):
            r.result = f"DELETE HTTP {response.status_code}"
            if response.is_error:
                try:
                    error = response.json().get("error") or {}
                    for field in ("code", "error_subcode"):
                        if type(error.get(field)) is int:
                            r.result += f" · {field} {error[field]}"
                except (ValueError, AttributeError):
                    pass

        result = request(
            "DELETE", GRAPH + key, token(a), response_observer=record_delete_response
        )
        if not (r.result or "").startswith("DELETE HTTP"):
            record_delete_response(result)
        response = result.json()
    else:
        if not r.authorized and a.platform == "Instagram":
            node = graph(a, key, params={"fields": "id,text,media,hidden,from"})
            author = (node.get("from") or {}).get("id")
            if (
                node.get("id") != m.external
                or node.get("text") != reveal(m.body)
                or not c.post
                or (node.get("media") or {}).get("id") != c.post
                or not author
                or author in (a.external, a.page_id)
                or node.get("hidden") is not False
            ):
                raise ProviderError(
                    "Comment changed or visibility cannot be verified. Review manually."
                )
        response = graph(
            a,
            key,
            "POST",
            data={
                ("is_hidden" if a.platform == "Facebook" else "hide"): str(
                    r.action == "Hide"
                ).lower()
            },
        )
    if (
        a.platform != "YouTube"
        and response is not True
        and not (isinstance(response, dict) and response.get("success") is True)
    ):
        raise Unknown("Unconfirmed moderation")
    if r.action == "Delete":
        r.result += " · success=true"
        try:
            # A missing list entry alone never establishes removal. Require the
            # provider's delete success, a missing direct object AND an accessible edge.
            probe = httpx.get(
                GRAPH + key,
                headers={"Authorization": "Bearer " + token(a)},
                params={"fields": "id"},
                timeout=8,
            )
            error = probe.json().get("error") or {}
            r.result += f" · GET HTTP {probe.status_code} · code {error.get('code')}/{error.get('error_subcode')}"
            if not (
                probe.status_code in (400, 404)
                and error.get("code") == 100
                and error.get("error_subcode") == 33
            ):
                raise Unknown("Deletion readback inconclusive.")
            if comment_present(a, edge, m.external):
                raise Unknown("Comment still listed after deletion.")
        except (
            Wait,
            ProviderError,
            Unknown,
            ValueError,
            KeyError,
            AttributeError,
            httpx.HTTPError,
        ) as exc:
            raise Unknown("Deletion accepted. Removal unconfirmed.") from exc
    if a.platform in ("Facebook", "Instagram") and r.action in ("Hide", "Restore"):
        try:
            field = "is_hidden" if a.platform == "Facebook" else "hidden"
            actual = graph(a, key, params={"fields": "id," + field})
        except (ProviderError, Wait, Unknown) as exc:
            raise Unknown("Check Meta visibility before retrying.") from exc
        if actual.get("id") != m.external or actual.get(field) is not (
            r.action == "Hide"
        ):
            raise Unknown("Meta has not confirmed the visibility change.")
    return {"Hide": "Hidden", "Restore": "Visible", "Delete": "Deleted"}[r.action]


def notify(db, n):
    if not approved("notify"):
        raise ProviderError("WhatsApp sending is locked")
    dep = db.get(Dept, n.department)
    if not (dep.enabled and dep.optin and dep.phone):
        raise ProviderError("Department opt-in or number missing")
    a = (
        db.query(Account)
        .filter_by(
            demo=False,
            platform="WhatsApp",
            status="Connected",
            external=env("WHATSAPP_PHONE_NUMBER_ID"),
        )
        .first()
    )
    if not a:
        raise ProviderError("Connect the configured WhatsApp sender")
    from app.services import notification as delivery

    destination = reveal(dep.phone)
    state = delivery.recipient_state(db, dep)
    if not DEMO and (n.external or state == "Recipient opted out"):
        raise ProviderError("Already submitted or recipient opted out")
    active = not DEMO and state == "Active chat"
    template = env("WHATSAPP_TEST_TEMPLATE", "hello_world")
    components = []
    if n.lead:
        l = db.get(Lead, n.lead)
        c = db.get(Customer, db.get(Thread, l.thread).customer)
        if c.consent != "yes" or not c.phone or l.department != dep.id:
            raise ProviderError("Consent or department changed")
        template = env(
            "WHATSAPP_COMPLAINT_TEMPLATE"
            if l.intent == "Complaints"
            else "WHATSAPP_LEAD_TEMPLATE"
        )
        if not active and not template:
            raise ProviderError("Approved template required")

        values = delivery.values(db, dep, l)
        if not DEMO:
            if n.external or reveal(dep.phone) == values[2]:
                raise ProviderError("Already submitted or recipient is the customer")
            release_snapshot(db)
            try:
                reason = "" if active else delivery.verify_template(a, l)
            except (ProviderError, Unknown, KeyError, ValueError) as exc:
                raise Wait(
                    "WhatsApp preflight blocked · "
                    + (
                        str(exc)
                        if isinstance(exc, ProviderError)
                        else "Sender verification unavailable"
                    )
                ) from None
            if reason:
                raise Wait("WhatsApp preflight blocked · " + reason)
            db.expire_all()
            if (
                not approved("notify")
                or n.external
                or c.consent != "yes"
                or l.department != dep.id
                or not dep.enabled
                or not dep.optin
                or not dep.phone
                or reveal(dep.phone) != destination
                or delivery.blockers(db,dep,l)
                or (active and delivery.recipient_state(db,dep) != "Active chat")
                or delivery.values(db, dep, l) != values
                or reveal(dep.phone) == values[2]
            ):
                raise ProviderError("Contact consent or destination changed")
            release_snapshot(db)
        components = [
            {
                "type": "body",
                "parameters": [
                    {"type": "text", "text": " ".join(v.split())} for v in values
                ],
            }
        ]
    payload = {"messaging_product":"whatsapp","to":destination.lstrip("+")}
    if active:
        body = delivery.render(values) if n.lead else f"SocialPilot AI · {dep.name} test notification"
        payload.update(type="text",text={"body":body})
    else:
        payload.update(type="template",template={
            "name": template,
            "language": {"code": env("WHATSAPP_LANGUAGE", "en_US")},
            "components": components,
        })
    data = graph(a, a.external + "/messages", "POST", json=payload)
    mid = data["messages"][0].get("id")
    if not mid:
        raise Unknown("WhatsApp acceptance unknown")
    return mid


def publication_url(a, key):
    if a.platform == "YouTube":
        return "https://www.youtube.com/watch?v=" + key
    field = "permalink" if a.platform == "Instagram" else "permalink_url"
    return graph(a, key, params={"fields": field}).get(field, "")


def verify_reply(db, msg):
    """GET only. A verification retry must never repeat a provider write."""
    from app.services.engagement import context

    _, customer, a = context(db, msg)
    src = db.query(Message).filter_by(event=msg.event, sender="Customer").one()
    if a.platform == "Facebook" and msg.kind == "Comment":
        from app.integrations.facebook_public import verify

        return verify(db, a, src, msg)
    release_snapshot(db)
    body = reveal(msg.body)
    if a.platform == "YouTube":
        data = request(
            "GET",
            YT + "comments",
            token(a),
            params={"id": msg.external, "part": "snippet", "textFormat": "plainText"},
        ).json()
        for item in data.get("items", []):
            v = item["snippet"]
            if (
                item["id"] == msg.external
                and v.get("parentId")
                == ((src.decision or {}).get("youtubeRoot") or src.external)
                and v.get("authorChannelId", {}).get("value") == a.external
                and v.get("textOriginal", v.get("textDisplay")) == body
                and v.get("moderationStatus", "published") == "published"
            ):
                return
    elif msg.kind == "Comment":
        from app.integrations.sync import pages

        ig = a.platform == "Instagram"
        if ig:
            # Instagram flattens nested replies under the top-level comment.
            # Compare both objects directly, including media, owner and exact body.
            fields = {"fields": "id,parent_id,media,hidden,text,from"}
            source = graph(a, quote(src.external, safe=""), params=fields)
            published = graph(a, quote(msg.external, safe=""), params=fields)
            media_id = (source.get("media") or {}).get("id")
            if (
                source.get("id") == src.external
                and published.get("id") == msg.external
                and published.get("parent_id")
                == (source.get("parent_id") or src.external)
                and media_id
                and (published.get("media") or {}).get("id") == media_id
                and published.get("hidden") is False
                and (published.get("from") or {}).get("id") == a.external
                and published.get("text") == body
            ):
                return
            raise Wait("Instagram has not confirmed this reply on the original thread.")
        path = quote(src.external, safe="") + ("/replies" if ig else "/comments")
        field = "text" if ig else "message"
        for v in pages(a, path, {"fields": "id,from," + field, "limit": 100}):
            if (
                v.get("id") == msg.external
                and (v.get("from") or {}).get("id") == a.external
                and v.get(field) == body
            ):
                return
    else:
        platform = "instagram" if a.platform == "Instagram" else "messenger"
        threads = graph(
            a,
            (a.page_id or a.external) + "/conversations",
            params={
                "user_id": customer.external,
                "platform": platform,
                "fields": "id",
                "limit": 5,
            },
        )
        for thread in threads.get("data", []):
            results = graph(
                a,
                quote(thread["id"], safe="") + "/messages",
                params={"fields": "id,from,to,message", "limit": 25},
            )
            for v in results.get("data", []):
                if (
                    v.get("id") == msg.external
                    and v.get("message") == body
                    and (v.get("from") or {}).get("id") == a.external
                    and any(
                        x.get("id") == customer.external
                        for x in (v.get("to") or {}).get("data", [])
                    )
                ):
                    return
    raise Wait("Waiting for matching provider readback.")
