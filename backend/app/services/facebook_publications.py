"""Read projection. Preserve feed IDs as independent targets for comments."""

import re
from urllib.parse import urlsplit, parse_qs
from app.models import Account, Publication


def video_key(url):
    parsed = urlsplit(url or "")
    if parsed.hostname not in {
        "facebook.com",
        "www.facebook.com",
        "m.facebook.com",
    } and not (url or "").startswith("/"):
        return ""
    match = re.fullmatch(r"/(?:reel|reels|(?:[^/]+/)?videos)/(\d+)/?", parsed.path)
    if match:
        return match[1]
    if parsed.path.rstrip("/") == "/watch":
        key = parse_qs(parsed.query).get("v", [""])[0]
        return key if key.isdigit() else ""
    return ""


def evidence(item):
    # Deliberately exclude names, raw targeting, and signed media locations.
    return dict(
        published=item.get("is_published", item.get("published")),
        audience=(item.get("privacy") or {}).get("value", ""),
        targeted=bool(item.get("targeting") or item.get("feed_targeting")),
        video=video_key(item.get("permalink_url", "")),
        attachments=[
            str(x["target"]["id"])
            for x in (item.get("attachments") or {}).get("data", [])
            if "video" in x.get("type", "") and (x.get("target") or {}).get("id")
        ],
    )


def canonical(db):
    groups = {}
    for row, platform in (
        db.query(Publication, Account.platform)
        .join(Account, Publication.account == Account.id)
        .order_by(Publication.id.desc())
    ):
        key = ("row", row.id)
        if platform == "Facebook" and row.external and row.status == "Published":
            # Shares may attach the very same video. Only a video permalink
            # or a provider video ID identifies its original publication.
            video = video_key(row.url) or (row.facebook_evidence or {}).get("video")
            if not video and row.facebook_reel and row.external == row.container:
                video = row.external
            key = (
                (row.account, "video", video)
                if video
                else (row.account, "post", row.external)
            )
        groups.setdefault(key, []).append(row)
    for records in groups.values():
        primary = max(
            records, key=lambda p: (bool(p.authorized_at), bool(p.facebook_reel), -p.id)
        )
        yield primary, records


def visibility(records):
    evidence = [p.facebook_evidence for p in records if p.facebook_evidence]
    if any(v.get("published") is False for v in evidence):
        return "Facebook reports unpublished"
    if any(
        v.get("targeted") or v.get("audience") not in ("EVERYONE", "", None)
        for v in evidence
    ):
        return "Restricted audience"
    if any(v.get("audience") == "EVERYONE" for v in evidence):
        return "Audience: Everyone · Public visibility unconfirmed"
    return "Public visibility unconfirmed"
