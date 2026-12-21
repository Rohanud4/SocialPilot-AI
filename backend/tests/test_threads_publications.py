import httpx
import pytest
from app.models import Account, Job, Event, Message, Publication, Session, Post, now
from app.integrations import social, sync
from app.workers import jobs
from app.core.config import seal, reveal
from app.services.security import add
from app.services.facebook_publications import canonical, visibility


def test_youtube_old_root_and_fresh_replies(client, monkeypatch):
    monkeypatch.setattr(jobs, "DEMO", False)
    monkeypatch.setenv("CONTACT_URL", "https://example.org/support")
    stamp = now()
    with Session.begin() as db:
        a = add(
            db,
            Account(
                platform="YouTube",
                demo=False,
                external="us",
                token=seal("test"),
                poll_cursor=stamp,
            ),
        )
        aid = a.id

    def item(key, author, text, parent=None):
        return {
            "id": key,
            "snippet": dict(
                authorChannelId={"value": author},
                videoId="v",
                textDisplay=text,
                publishedAt=stamp if parent else "2025-01-01T00:00:00Z",
                parentId=parent,
            ),
        }

    calls = []

    def fetch(method, url, token, params):
        assert method == "GET"
        cursor = params.get("pageToken")
        calls.append((url, cursor))
        if url.endswith("commentThreads"):
            if cursor:
                return httpx.Response(200, json={"items": []})
            return httpx.Response(
                200,
                json={
                    "items": [
                        dict(
                            id="thread",
                            snippet=dict(
                                topLevelComment=item("root", "other", "Price kya hai"),
                                totalReplyCount=4,
                            ),
                        )
                    ],
                    "nextPageToken": "older",
                },
            )
        assert params["parentId"] == "root"
        if not cursor:
            return httpx.Response(
                200,
                json={
                    "items": [item("own", "us", "ignore", "root")],
                    "nextPageToken": "more",
                },
            )
        return httpx.Response(
            200,
            json={
                "items": [
                    item("reply", "other", "Okay", "root"),
                    item("stranger", "third", "Hello", "root"),
                    item("wrong", "other", "Hi", "unrelated"),
                ]
            },
        )

    monkeypatch.setattr(social, "request", fetch)
    jobs.poll()
    jobs.poll()
    with Session() as db:
        assert len(calls) == 8
        assert db.query(Event).filter_by(account=aid).count() == 3
        m = db.query(Message).filter_by(external="reply").one()
        assert m.thread == db.query(Message).filter_by(external="root").one().thread
        assert m.thread != db.query(Message).filter_by(external="stranger").one().thread
        assert (
            m.decision["youtubeThread"] == "thread"
            and m.decision["youtubeRoot"] == "root"
        )
        assert m.language == "Hinglish" and m.intent == "Sales"
        assert db.query(Message).filter_by(event=m.event, sender="AI").count() == 1
        assert not db.query(Job).count()
        assert "https://example.org/support" in m.decision["customer_reply"]
        assert "number" not in m.decision["customer_reply"]


def test_reply_target_and_readback(monkeypatch):
    from app.models import Thread, Customer

    with Session.begin() as db:
        a = db.query(Account).filter_by(platform="YouTube").one()
        a.token = seal("example")
        c = add(db, Customer(account=a.id, external="author"))
        th = add(db, Thread(customer=c.id))
        e = add(db, Event(account=a.id, external="child"))
        add(
            db,
            Message(
                thread=th.id,
                event=e.id,
                external="child",
                sender="Customer",
                kind="Comment",
                decision={"youtubeRoot": "root"},
            ),
        )
        out = add(
            db,
            Message(
                thread=th.id,
                event=e.id,
                sender="Human",
                kind="Comment",
                body=seal("Thanks"),
            ),
        )

        def request(method, url, t, params, **kw):
            if method == "POST":
                assert kw["json"]["snippet"]["parentId"] == "root"
                return httpx.Response(200, json={"id": "sent"})
            key = params["id"]
            return httpx.Response(
                200,
                json={
                    "items": [
                        dict(
                            id=key,
                            snippet=dict(
                                parentId="root",
                                authorChannelId={
                                    "value": "author" if key == "child" else a.external
                                },
                                textOriginal="Thanks",
                            ),
                        )
                    ]
                },
            )

        monkeypatch.setattr(social, "request", request)
        out.external = social.reply(db, out)
        social.verify_reply(db, out)
        monkeypatch.setattr(
            social,
            "request",
            lambda *args, **kwargs: httpx.Response(200, json={"items": []}),
        )
        with pytest.raises(social.ProviderError):
            social.reply(db, out)


def test_facebook_aliases_and_shares(client, monkeypatch):
    with Session.begin() as db:
        a = db.query(Account).filter_by(platform="Facebook").one()
        p = add(db, Post(request="original"))
        reel = add(
            db,
            Publication(
                account=a.id,
                post=p.id,
                external="42",
                container="42",
                facebook_reel=True,
                status="Published",
                authorized_at=now(),
                published=now(),
                url="https://www.facebook.com/reel/42/",
            ),
        )
        feed = [
            dict(
                id="1_" + str(i),
                permalink_url="https://facebook.com/" + path,
                created_time=now(),
                is_published=True,
                privacy={"value": "EVERYONE"},
                attachments={
                    "data": [{"target": {"id": "42"}, "type": "video_inline"}]
                },
            )
            for i, path in enumerate(
                ["reel/42/?ref=share", "page/posts/2", "page/posts/3"]
            )
        ]
        monkeypatch.setattr(sync, "pages", lambda *args: iter(feed))
        assert sync.posts(db, a) == 3 and sync.posts(db, a) == 0
        rows = list(canonical(db))
        assert len(rows) == 3 and db.query(Publication).count() == 4
        group = next(records for v, records in rows if v.id == reel.id)
        assert len(group) == 2 and "unconfirmed" in visibility(group)
        feed[0]["is_published"] = False
        sync.posts(db, a)
        assert "unpublished" in visibility(group)
    assert len(client.get("/records/posts").json()) == 3


def test_no_second_facebook_finish(monkeypatch):
    def read(a, key, method="GET", **kwargs):
        assert method == "GET" and key == "42"
        return {
            "id": "42",
            "status": {"publishing_phase": {"publish_status": "published"}},
        }

    monkeypatch.setattr(social, "graph", read)
    assert (
        social.facebook_reel(
            Account(external="1"),
            Publication(container="42", upload_session=""),
            None,
            "",
            lambda s: None,
        )
        == "42"
    )


def test_youtube_absence_is_reversible():
    from app.models import Customer, Thread, Comment

    with Session.begin() as db:
        a = db.query(Account).filter_by(platform="YouTube").one()
        customer = add(db, Customer(account=a.id, external="author"))
        thread = add(db, Thread(customer=customer.id))
        event = add(db, Event(account=a.id, external="reply"))
        msg = add(
            db,
            Message(
                thread=thread.id,
                event=event.id,
                kind="Comment",
                sender="Customer",
                external="reply",
            ),
        )
        comment = add(db, Comment(message=msg.id))
        sync.reconcile_youtube(db, a, [], now())
        assert msg.decision["youtubeMissing"] and comment.visibility != "Deleted"
        sync.archive(
            db,
            a,
            dict(
                event="reply", customer="author", youtubeRoot="top", youtubeThread="th"
            ),
        )
        assert not msg.decision["youtubeMissing"] and not db.query(Job).count()
