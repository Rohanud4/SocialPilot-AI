import hashlib
import hmac
import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from app.agents import workflow
from app.core import config
from app.ingress import app as gateway
from app.integrations import oauth, social, sync
from app.models import (
    Account,
    Comment,
    Delivery,
    Event,
    Job,
    Lead,
    Media,
    Message,
    Post,
    Publication,
    Session,
)
from app.services.security import add
from app.webhooks import meta
from app.workers import jobs


@pytest.fixture
def remote(monkeypatch):
    for module in (social, oauth, meta, workflow, jobs, config):
        monkeypatch.setattr(module, "DEMO", False)
    for key in (
        "META_APP_ID",
        "META_APP_SECRET",
        "META_VERIFY_TOKEN",
        "GOOGLE_CLIENT_ID",
        "GOOGLE_CLIENT_SECRET",
    ):
        monkeypatch.setenv(key, "test-" + key)
    for key in ("ALLOW_REPLIES", "ALLOW_MODERATION", "ALLOW_WHATSAPP", "ALLOW_PUBLISH"):
        monkeypatch.setenv(key, "false")
    monkeypatch.setattr(oauth, "BASE", "https://callback.invalid")
    calls = []

    def mock(method, url, **kwargs):
        calls.append((method, url, kwargs))

        def result(obj):
            return httpx.Response(200, json=obj)

        if url == social.GOOGLE:
            return result(
                dict(
                    access_token="yt-access",
                    refresh_token="yt-refresh",
                    expires_in=3600,
                    scope=" ".join(sync.SCOPES["YouTube"]),
                )
            )
        if url.endswith("/oauth/access_token"):
            return result(dict(access_token="meta-user"))
        if url.endswith("/debug_token"):
            return result(
                dict(
                    data=dict(
                        is_valid=True,
                        app_id="test-META_APP_ID",
                        scopes=sync.SCOPES["Instagram"] + sync.SCOPES["Facebook"],
                    )
                )
            )
        if url.endswith("/me/permissions"):
            return result(dict(data=[]))
        if url.endswith("/me/accounts"):
            return result(
                dict(
                    data=[
                        dict(
                            id="fb1",
                            name="Page",
                            access_token="page-access",
                            instagram_business_account={
                                "id": "ig1",
                                "username": "studio",
                            },
                        )
                    ]
                )
            )
        if url.endswith("/ig1"):
            return result(dict(id="ig1", username="studio", followers_count=100))
        if url.endswith("/fb1"):
            return result(dict(id="fb1", name="Page"))
        if url.endswith("/media"):
            return result(
                dict(
                    data=[
                        dict(
                            id="post1",
                            caption="IG",
                            timestamp="2026-01-01T10:00:00Z",
                            permalink="https://instagram.com/p/demo",
                        )
                    ]
                )
            )
        if url.endswith("/posts"):
            return result(
                dict(
                    data=[
                        dict(
                            id="post1",
                            message="FB",
                            created_time="2026-01-01T10:00:00Z",
                            permalink_url="https://facebook.com/post1",
                        )
                    ]
                )
            )
        if url.endswith("/comments"):
            return result(
                dict(
                    data=[
                        {
                            "id": "comment1",
                            "message": "Price?",
                            "text": "Price?",
                            "from": {"id": "customer"},
                        }
                    ]
                )
            )
        if url.endswith("/channels"):
            return result(
                dict(
                    items=[
                        dict(
                            id="channel",
                            snippet=dict(title="Channel"),
                            statistics={"viewCount": "987"},
                            contentDetails=dict(
                                relatedPlaylists=dict(uploads="playlist")
                            ),
                        )
                    ]
                )
            )
        if url.endswith("/playlistItems"):
            return result(
                dict(
                    items=[
                        dict(
                            snippet=dict(
                                title="Demo", publishedAt="2026-01-01T00:00:00Z"
                            ),
                            contentDetails=dict(videoId="video1"),
                        )
                    ]
                )
            )
        if url.endswith("/commentThreads"):
            return result(
                dict(
                    items=[
                        dict(
                            snippet=dict(
                                topLevelComment=dict(
                                    id="ytc",
                                    snippet=dict(
                                        authorChannelId={"value": "customer"},
                                        videoId="video1",
                                        textDisplay="Price?",
                                        publishedAt="2026-01-02T00:00:00Z",
                                    ),
                                )
                            )
                        )
                    ]
                )
            )
        raise AssertionError("unexpected request")

    monkeypatch.setattr(httpx, "request", mock)
    return calls


@pytest.mark.parametrize(
    "platform,external", [("Instagram", "ig1"), ("Facebook", "fb1")]
)
def test_business_login(client, remote, monkeypatch, platform, external):
    monkeypatch.setenv("META_LOGIN_CONFIG_" + platform.upper(), "123456")
    monkeypatch.setenv("FACEBOOK_PAGE_ACCESS_TOKEN", "unused")
    monkeypatch.setenv("INSTAGRAM_ACCESS_TOKEN", "unused")
    r = client.post("/accounts/connect", json={"platform": platform})
    q = parse_qs(urlparse(r.json()["url"]).query)
    assert not remote
    assert q["config_id"] == ["123456"] and q["response_type"] == ["code"]
    assert "scope" not in q and "auth_type" not in q
    assert q["redirect_uri"] == ["https://callback.invalid/oauth/callback"]
    callback = {"code": "one-use", "state": q["state"][0]}
    assert (
        client.get(
            "/oauth/callback", params=callback, follow_redirects=False
        ).status_code
        == 303
    )
    assert client.get("/oauth/callback", params=callback).status_code == 403
    exchanges = [
        kw["params"] for _, url, kw in remote if url.endswith("/oauth/access_token")
    ]
    assert len(exchanges) == 2
    assert exchanges[0]["redirect_uri"] == q["redirect_uri"][0]
    assert exchanges[1]["grant_type"] == "fb_exchange_token"
    with Session() as db:
        a = db.query(Account).filter_by(demo=False).one()
        assert a.external == external and a.page_id == "fb1" and a.status == "Connected"
        assert config.reveal(a.token) == "page-access"
        flags = sync.permissions(a)
        assert not flags["messengerUnavailable"]
        assert "pages_messaging" not in flags["missing"]
        if platform == "Facebook":
            assert "Messenger" in flags["features"]
        if platform == "Instagram":
            assert "DMs" in flags["features"]
    original = oauth.request

    def subscription(method, url, *args, **kwargs):
        if url.endswith("/subscribed_apps"):
            if method == "GET":
                return httpx.Response(200, json={"data": []})
            assert set(kwargs["data"]["subscribed_fields"].split(",")) == {
                "feed",
                "messages",
            }
            return httpx.Response(200, json={"success": True})
        return original(method, url, *args, **kwargs)

    monkeypatch.setattr(oauth, "request", subscription)
    assert (
        client.post(f"/accounts/{a.id}", json={"action": "Subscribe"}).json()["status"]
        == "Connected"
    )


@pytest.mark.parametrize("platform", ["Instagram", "Facebook", "YouTube"])
def test_oauth_sync(client, remote, platform):
    r = client.post("/accounts/connect", json={"platform": platform})
    assert r.is_success, r.text
    q = parse_qs(urlparse(r.json()["url"]).query)
    assert "instagram_business_" not in q["scope"][0]
    assert set(sync.SCOPES[platform]) == set(q["scope"][0].replace(",", " ").split())
    q = {"state": q["state"][0], "code": "one-use"}
    assert (
        client.get("/oauth/callback", params=q, follow_redirects=False).status_code
        == 303
    )
    assert client.get("/oauth/callback", params=q).status_code == 403
    with Session() as db:
        a = db.query(Account).filter_by(demo=False).one()
        assert a.token not in ("yt-access", "page-access") and a.name
        if platform == "YouTube":
            assert a.stats["viewCount"] == "987"
    for action, expected in [
        ("Test", 0),
        ("Sync Posts", 1),
        ("Sync Comments", 1),
        ("Sync Comments", 0),
    ]:
        result = client.post(f"/accounts/{a.id}", json={"action": action})
        assert result.json()["imported"] == expected, result.text
        assert "page-access" not in result.text and "yt-access" not in result.text
    with Session() as db:
        assert db.query(Publication).one().url.startswith("https://")
        assert db.query(Comment).count() == 1
        assert db.query(Job).count() == db.query(Lead).count() == 0
        assert db.query(Message).one().status == "Imported"
    assert not [
        url for method, url, _ in remote if method != "GET" and url != social.GOOGLE
    ]


@pytest.mark.parametrize("platform", ["Instagram", "Facebook"])
def test_webhook_queue(client, remote, platform):
    with Session.begin() as db:
        add(
            db,
            Account(
                external="owner",
                platform=platform,
                demo=False,
                token=config.seal("private"),
            ),
        )
    challenge = client.get(
        "/webhooks/meta",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "test-META_VERIFY_TOKEN",
            "hub.challenge": "ok",
        },
    )
    assert challenge.text == "ok"
    change = (
        {
            "field": "comments",
            "value": {
                "from": {"id": "customer"},
                "id": "one",
                "text": "Price?",
                "media": {"id": "post"},
            },
        }
        if platform == "Instagram"
        else {
            "field": "feed",
            "value": {
                "item": "comment",
                "verb": "add",
                "message": "Price?",
                "comment_id": "one",
                "from": {"id": "customer"},
            },
        }
    )
    payload = json.dumps(
        {
            "entry": [
                {
                    "id": "owner",
                    "changes": [change],
                    "messaging": [
                        {
                            "sender": {"id": "customer"},
                            "message": {"mid": "two", "text": "+12025550123"},
                        },
                        {
                            "sender": {"id": "owner"},
                            "message": {"mid": "echo", "text": "echo", "is_echo": True},
                        },
                    ],
                }
            ]
        }
    ).encode()
    assert client.post("/webhooks/meta", content=payload).status_code == 403
    headers = {
        "x-hub-signature-256": "sha256="
        + hmac.new(b"test-META_APP_SECRET", payload, hashlib.sha256).hexdigest()
    }
    for _ in range(2):
        assert client.post(
            "/webhooks/meta", headers=headers, content=payload
        ).is_success
    with Session.begin() as db:
        assert db.query(Delivery).count() == 1 and db.query(Message).count() == 0
        j = db.query(Job).one()
        jobs.finish(db, j)
        assert j.state == "Done", j.error
        assert db.query(Event).count() == 2 and db.query(Job).count() == 1
        assert db.query(Message).filter_by(sender="AI", status="Draft").count() == 2
    assert not remote


@pytest.mark.parametrize(
    "owner,marked", [("0", False), ("owner", True), ("other", False), ("owner", False)]
)
def test_instagram_dashboard_receipts(client, remote, owner, marked, caplog):
    from app.models import Audit, Customer, Notice

    with Session.begin() as db:
        add(db, Account(platform="Instagram", external="owner", demo=False))
    sender = {"id": "customer"}
    message = {"sender": sender, "message": {"mid": "dm1", "text": "Price?"}}
    comment = {
        "from": sender,
        "id": "comment1",
        "text": "Price?",
        "media": {"id": "post"},
    }
    entry = {
        "id": owner,
        "is_test": marked,
        "changes": [
            {"field": "comments", "value": comment},
            {"field": "messages", "value": message},
        ],
        "messaging": [message],
    }
    raw = json.dumps({"object": "instagram", "entry": [entry]}).encode()
    sig = "sha256=" + hmac.new(b"test-META_APP_SECRET", raw, hashlib.sha256).hexdigest()
    headers = {"x-hub-signature-256": sig}
    with caplog.at_level("INFO", logger="uvicorn.error"):
        assert (
            client.post(
                "/webhooks/meta", content=raw + b" ", headers=headers
            ).status_code
            == 403
        )
        for _ in range(2):
            assert (
                client.post("/webhooks/meta", content=raw, headers=headers).status_code
                == 200
            )
    logs = " ".join(r.getMessage() for r in caplog.records if r.name == "uvicorn.error")
    assert "status=403 signature=rejected" in logs
    assert "status=200 signature=verified" in logs and "duplicate=True" in logs
    assert sig not in logs and "Price?" not in logs
    with Session.begin() as db:
        job = db.query(Job).one()
        jobs.finish(db, job)
        assert job.state == "Done", job.error
        assert db.query(Delivery).count() == 1
        assert not db.query(Lead).count() and not db.query(Notice).count()
        if owner == "owner" and not marked:
            assert db.query(Event).count() == 2 and db.query(Comment).count() == 1
        else:
            assert not db.query(Customer).count() and not db.query(Message).count()
            assert not db.query(Comment).count() and not db.query(Event).count()
            assert db.query(Job).count() == 1
            if owner == "other":
                assert (
                    db.query(Audit)
                    .filter(Audit.detail.contains("Unmatched account"))
                    .count()
                    == 2
                )
    if owner == "0" or marked:
        snapshot = client.get("/workspace").json()
        rows = [
            a for a in snapshot["activity"] if a["action"].startswith("Instagram test")
        ]
        assert {a["action"] for a in rows} == {
            "Instagram test · Comment",
            "Instagram test · Message",
        }
        assert all(
            a["platform"] == "Instagram" and "Verified sample" in a["detail"]
            for a in rows
        )
        assert "Price?" not in str(rows)
    assert not remote


def test_carousel(remote, monkeypatch):
    calls = []

    def graph(a, path, *args, **kwargs):
        calls.append((path, kwargs))
        return (
            {"status_code": "FINISHED"}
            if "params" in kwargs
            else {"id": str(len(calls))}
        )

    monkeypatch.setattr(social, "graph", graph)
    with Session.begin() as db:
        media = [
            add(db, Media(file=str(i), kind=k))
            for i, k in enumerate(["image", "video"])
        ]
        post = add(db, Post(media=media[0].id, additional=[media[1].id]))
        p = add(db, Publication(post=post.id, account=1))
        with pytest.raises(social.Wait):
            social.publish(db, p)
        assert len(p.children) == 2 and calls[4][1]["data"]["media_type"] == "CAROUSEL"
        assert social.publish(db, p) and calls[-1][0].endswith("media_publish")


def test_refresh(remote):
    a = Account(
        status="Connected",
        platform="YouTube",
        expires="2000",
        refresh=config.seal("old"),
    )
    assert social.token(a) == "yt-access" and config.reveal(a.refresh) == "yt-refresh"


def test_gateway_excludes_workspace():
    c = TestClient(gateway)
    for path in (
        "/docs",
        "/workspace",
        "/auth/login",
        "/api/auth/login",
        "/assets/../workspace",
    ):
        assert c.get(path).status_code == 404
    assert c.post("/auth/login", json={}).status_code == 404


def test_no_secrets_on_provider_error(monkeypatch):
    monkeypatch.setattr(
        httpx,
        "request",
        lambda *args, **kwargs: httpx.Response(
            400, json={"error": {"code": 190, "message": "client_secret=PRIVATE"}}
        ),
    )
    with pytest.raises(social.ProviderError) as err:
        social.request("GET", "https://invalid.invalid")
    assert "PRIVATE" not in str(err.value)


def test_forbidden_publish(client, monkeypatch):
    from app.routes import api

    monkeypatch.setattr(api, "DEMO", False)
    assert (
        client.post("/posts", json={"accounts": [1], "caption": "test"}).status_code
        == 403
    )


def test_youtube_poll_isolated_watermark(remote, monkeypatch):
    monkeypatch.setenv("CONTACT_URL", "https://example.org/contact")
    with Session.begin() as db:
        a = add(
            db,
            Account(
                platform="YouTube",
                external="channel",
                demo=False,
                token=config.seal("yt"),
                poll_cursor="2026-01-01T00:00:00+00:00",
            ),
        )
        a.synced = "2026-01-03T00:00:00+00:00"
    jobs.poll()
    jobs.poll()
    with Session() as db:
        assert db.query(Event).count() == 1
        reply = db.query(Message).filter_by(sender="AI").one()
        assert (
            reply.status == "Draft"
            and "https://example.org/contact" in config.reveal(reply.body)
        )
        assert db.query(Job).count() == 0


def test_facebook_content_paths(monkeypatch, remote):
    seen = []

    def fake(a, path, method, **kw):
        seen.append(path)
        return {"id": "media", "post_id": "post"}

    monkeypatch.setattr(social, "graph", fake)
    with Session.begin() as db:
        a = add(db, Account(platform="Facebook", external="page", demo=False))
        for kind in ("", "image", "video"):
            post = add(db, Post(caption="Test"))
            if kind:
                item = add(db, Media(file="file" + kind, kind=kind))
                (config.MEDIA / item.file).write_bytes(b"mock media")
                post.media = item.id
            social.publish(db, Publication(account=a.id, post=post.id))
    assert seen == ["page/feed", "page/photos", "page/videos"]


def test_youtube_resumable_metadata(remote, monkeypatch):
    calls = []

    def fake(method, url, *args, **kwargs):
        calls.append((method, kwargs))
        if method == "POST":
            return httpx.Response(
                200, headers={"Location": "https://www.googleapis.com/upload/session"}
            )
        return httpx.Response(200, json={"id": "short"})

    monkeypatch.setattr(social, "request", fake)
    with Session.begin() as db:
        item = add(db, Media(file="short.mp4", kind="video"))
        (config.MEDIA / item.file).write_bytes(b"mock")
        account = add(
            db,
            Account(
                platform="YouTube", external="mine", demo=False, token=config.seal("yt")
            ),
        )
        post = add(
            db, Post(media=item.id, title="Short", tags=["test"], visibility="unlisted")
        )
        assert (
            social.publish(db, Publication(account=account.id, post=post.id)) == "short"
        )
    assert calls[0][1]["json"]["status"]["privacyStatus"] == "unlisted"
    assert calls[0][1]["json"]["snippet"]["tags"] == ["test"] and calls[1][0] == "PUT"


def test_webhook_retry(remote):
    with Session.begin() as db:
        delivery = add(db, Delivery(payload=config.seal("bad data"), signature="one"))
        job = add(
            db, Job(kind="ingest", target=delivery.id, key="ingest:1", attempts=1)
        )
        jobs.finish(db, job)
        assert job.state == "Queued" and "bad data" not in job.error
        job.attempts = 5
        jobs.finish(db, job)
        assert job.state == "Failed"


def test_live_session_does_not_preview_with_keys(client, monkeypatch):
    monkeypatch.setenv("META_APP_ID", "example")
    assert (
        client.post("/posts", json={"caption": "test", "accounts": [2]}).status_code
        == 409
    )


def test_rate_limit(monkeypatch):
    monkeypatch.setattr(httpx, "request", lambda *args, **kwargs: httpx.Response(429))
    with pytest.raises(social.Wait):
        social.request("GET", "https://example.invalid")


@pytest.mark.parametrize("platform", ["Instagram", "Facebook"])
def test_expired_page_token_offers_login(client, remote, monkeypatch, platform):
    monkeypatch.setenv("FACEBOOK_PAGE_ACCESS_TOKEN", "expired-test-token")
    monkeypatch.setattr(
        httpx,
        "request",
        lambda *a, **kw: httpx.Response(401, json={"error": {"code": 190}}),
    )
    r = client.post("/accounts/connect", json={"platform": platform})
    assert r.status_code == 200
    assert urlparse(r.json()["url"]).hostname == "www.facebook.com"
    assert "expired-test-token" not in r.text


@pytest.mark.parametrize("path", ["/webhooks/meta", "/webhooks/whatsapp"])
def test_challenge(client, remote, path):
    args = {
        "hub.mode": "subscribe",
        "hub.verify_token": "test-META_VERIFY_TOKEN",
        "hub.challenge": "00042",
    }
    r = client.get(path, params=args)
    assert (
        r.status_code == 200
        and r.text == "00042"
        and r.headers["content-type"].startswith("text/plain")
    )
    for k in args:
        assert client.get(path, params={**args, k: ""}).status_code == 403
    assert (
        client.get(path, params={**args, "hub.verify_token": "wrong"}).status_code
        == 403
    )
    assert (
        client.get(path, params={**args, "hub.mode": "unsubscribe"}).status_code == 403
    )


def test_wa_receipts(client, remote, monkeypatch):
    from app.models import Notice, Audit

    monkeypatch.setenv("WHATSAPP_BUSINESS_ACCOUNT_ID", "123")
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "456")
    with Session.begin() as db:
        n = add(db, Notice(external="wamid.1", status="Accepted"))
        j = add(db, Job(key=f"notify:{n.id}", kind="notify", target=n.id, state="Done"))

    def post(state, stamp, sender="456", mid="wamid.1"):
        status = dict(id=mid, status=state, timestamp=stamp)
        if state == "failed":
            status["errors"] = [
                dict(
                    code=131030,
                    title="Recipient not on list",
                    error_data=dict(details="private details"),
                )
            ]
        value = dict(metadata=dict(phone_number_id=sender), statuses=[status])
        raw = json.dumps(
            dict(
                object="whatsapp_business_account",
                entry=[dict(id="123", changes=[dict(field="messages", value=value)])],
            )
        ).encode()
        sig = (
            "sha256="
            + hmac.new(b"test-META_APP_SECRET", raw, hashlib.sha256).hexdigest()
        )
        assert client.post("/webhooks/whatsapp", content=raw).status_code == 403
        assert (
            client.post(
                "/webhooks/whatsapp", content=raw, headers={"x-hub-signature-256": sig}
            ).status_code
            == 200
        )
        with Session.begin() as db:
            for job in db.query(Job).filter_by(kind="ingest", state="Queued"):
                jobs.finish(db, job)
                assert job.state == "Done"
            return db.get(Notice, n.id).status

    assert post("delivered", 0, "999") == "Accepted"
    assert post("sent", 1) == "Sent"
    assert post("failed", 2) == "Failed"
    assert post("failed", 2) == "Failed"
    assert post("failed", 3) == "Failed"
    assert post("sent", 4) == "Failed"
    with Session() as db:
        assert db.get(Job, j.id).state == "Failed"
        assert "131030" in db.get(Notice, n.id).error
        record = db.query(Delivery).filter_by(source="WhatsApp Failed").one()
        assert "private details" in config.reveal(record.payload)
        assert (
            "private details"
            not in db.query(Audit).filter_by(action="WhatsApp Failed").one().detail
        )
    assert post("delivered", 5) == "Delivered"
    assert post("read", 6) == "Read"
    assert post("failed", 7, mid="console") == "Read"
    with Session() as db:
        assert db.query(Delivery).filter_by(source="WhatsApp Failed").count() == 2
        assert db.get(Job, j.id).state == "Done"
    assert not remote
