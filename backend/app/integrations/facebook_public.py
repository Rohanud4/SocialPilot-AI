"""Page-side evidence for public comments. Never writes to Facebook."""

from app.core.config import reveal
from app.models import Comment, Customer, Message, Thread, now
from app.integrations import social
from urllib.parse import urlsplit


def require_public(node, label):
    if node.get("is_private") is not False or node.get("is_hidden") is not False:
        raise social.Wait(f"Facebook {label} hidden, private or visibility unknown.")


def verify(db, a, src, msg):
    from app.integrations.sync import pages

    post = db.query(Comment).filter_by(message=src.id).one().post
    social.release_snapshot(db)
    root = social.graph(a, post, params={"fields": "id,from,is_published,privacy"})
    if root.get("id") != post or (root.get("from") or {}).get("id") != a.external:
        raise social.ProviderError("Cannot verify Facebook post ownership.")
    if (
        root.get("is_published") is not True
        or (root.get("privacy") or {}).get("value") != "EVERYONE"
    ):
        raise social.Wait("Facebook post publication or public audience unconfirmed.")
    parent = social.graph(
        a, src.external, params={"fields": "id,is_hidden,is_private,permalink_url"}
    )
    require_public(parent, "parent comment")
    if parent.get("id") != src.external:
        raise social.Wait("Original Facebook comment hidden or visibility unknown.")
    path = urlsplit(parent.get("permalink_url") or "").path.split("/")
    if post.split("_")[-1] not in path and not src.external.startswith(
        post.split("_")[-1] + "_"
    ):
        raise social.ProviderError("Facebook comment does not match the original post.")
    fields = (
        "id,from,parent{id},message,is_hidden,is_private,permalink_url,created_time"
    )
    for node in pages(a, src.external + "/comments", dict(fields=fields, limit=100)):
        if node.get("id") != msg.external:
            continue
        if (
            (node.get("parent") or {}).get("id") != src.external
            or (node.get("from") or {}).get("id") != a.external
            or node.get("message") != reveal(msg.body)
        ):
            raise social.ProviderError("Facebook reply parent, Page or text mismatch.")
        require_public(node, "reply")
        link = node.get("permalink_url") or ""
        return dict(
            post=post,
            parent=src.external,
            reply=msg.external,
            page=a.external,
            checked=now(),
            url=link if link.startswith("https://www.facebook.com/") else "",
            hidden=False,
            private=False,
        )
    raise social.Wait("Facebook reply not found under the original comment.")


def record(msg, evidence):
    msg.decision = {**(msg.decision or {}), "facebookReply": evidence}
    msg.status = "Sent"


def enrich(db, a, src, item):
    """A signed event may arrive after polling. Bind only an exact Page/comment ID."""
    if not src or src.kind != "Comment" or src.external != item.get("event"):
        return
    c = db.get(Customer, db.get(Thread, src.thread).customer)
    uid = item.get("customer")
    if c.account != a.id or uid in (a.external, a.page_id):
        return
    if not uid:
        if (
            item.get("name")
            and c.name == "Unavailable"
            and c.external == "unavailable-" + src.external
        ):
            c.name = item["name"]
        return
    meta = dict(src.decision or {})
    if meta.get("facebookAuthor") not in (None, uid) or c.external not in (
        "unavailable-" + src.external,
        uid,
    ):
        return
    meta["facebookAuthor"] = uid
    if item.get("picture"):
        meta["picture"] = item["picture"]
    known = db.query(Customer).filter_by(account=a.id, external=uid).first()
    if not known:
        c.external = uid
    name = item.get("name") or (known.name if known else "")
    if name and c.name == "Unavailable":
        c.name = name
    if known and known.id != c.id:
        meta["matchedCustomer"] = known.id
    if src.decision != meta:
        src.decision = meta
