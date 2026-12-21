"""Exercise the real dispatcher without sending anything to provider APIs."""

import time
from importlib import import_module

import pytest

from app import models
from app.core import config
from app.integrations import social
from app.models import Account, Job, Media, Publication, Session
from app.services.security import digest
from app.workers import jobs
from tests.test_video_schedule import upload


@pytest.fixture
def locked_accounts(client, monkeypatch):
    for module in (models, config, jobs, social, import_module("app.routes.api")):
        monkeypatch.setattr(module, "DEMO", False)
    monkeypatch.setenv("ALLOW_PUBLISH", "true")
    monkeypatch.setattr(
        import_module("app.routes.api"), "MEDIA_BASE", "https://media.invalid"
    )
    with Session.begin() as db:
        for a in db.query(Account):
            a.demo = False
            assert not a.token
    return dict(
        accounts=[1, 2, 3], title="Test", request="unique-video", media=upload(client)
    )


def test_admin_intent_and_dispatch(client, locked_accounts):
    data = locked_accounts
    assert client.post("/posts", json=data).status_code == 403
    data.update(intent="now")
    assert client.post("/posts", json=data).status_code == 200
    assert client.post("/posts", json=data).json()["duplicate"]
    sched = jobs.scheduler()
    try:
        for _ in range(100):
            with Session() as db:
                if db.query(Job).filter_by(state="Failed").count() == 3:
                    break
            time.sleep(0.1)
        with Session() as db:
            assert db.query(Job).count() == 3
            for p in db.query(Publication):
                assert p.authorized_at and p.status == "Failed" and not p.published
                assert "Reconnect" in p.error
    finally:
        sched.shutdown()


def test_scheduled_survives_restart(client, locked_accounts):
    data = {**locked_accounts, "intent": "schedule", "due": "2099-01-01T00:20:00+05:30"}
    assert client.post("/posts", json=data).status_code == 200
    for _ in range(2):
        sched = jobs.scheduler()
        sched.shutdown()
    with Session() as db:
        assert (
            db.query(Job)
            .filter_by(state="Queued", due="2098-12-31T18:50:00+00:00")
            .count()
            == 3
        )
        assert all(
            p.authorized_at and p.status == "Scheduled" for p in db.query(Publication)
        )


def test_old_jobs_cannot_publish(client, locked_accounts):
    data = {**locked_accounts, "intent": "now", "accounts": [1]}
    client.post("/posts", json=data).raise_for_status()
    with Session.begin() as db:
        db.get(Publication, 1).authorized_at = None
    jobs.tick()
    with Session() as db:
        assert "Unapproved" in db.get(Publication, 1).error
        assert not db.get(Publication, 1).published
    assert client.post("/posts/1", json={"action": "Retry"}).status_code == 409


def test_ig_asset_range(client):
    with Session() as db:
        name = db.get(Media, upload(client)).file
    stamp = int(time.time()) + 60
    url = f"/assets/{name}"
    params = {"expires": stamp, "sig": digest(name + str(stamp))}
    assert client.head(url, params=params).status_code == 200
    r = client.get(url, params=params, headers={"Range": "bytes=0-15"})
    assert r.status_code == 206 and len(r.content) == 16 and r.content[4:8] == b"ftyp"
    assert client.get(url, params={**params, "sig": "wrong"}).status_code == 403


def test_recover_ambiguous_jobs():
    with Session.begin() as db:
        p = Publication(authorized_at=models.now())
        db.add(p)
        db.flush()
        j = Job(kind="publish", target=p.id, state="Running")
        jobs.recover(db, j)
        assert j.state == p.status == "Review"
        p.external = "existing-id"
        jobs.recover(db, j)
        assert j.state == "Queued"


def test_signed_asset_is_scoped_and_expires(client):
    with Session() as db:
        name = db.get(Media, upload(client)).file
    stamp = int(time.time())
    for expires in [stamp - 1, stamp + 8000]:
        assert (
            client.get(
                "/assets/" + name,
                params={"expires": expires, "sig": digest(name + str(expires))},
            ).status_code
            == 403
        )
    expires = stamp + 60
    params = {"expires": expires, "sig": digest(name + str(expires))}
    assert (
        client.get("/assets/" + ("a" * 32) + ".mp4", params=params).status_code == 403
    )
    response = client.get("/assets/" + name, params=params)
    assert response.headers["content-type"] == "video/mp4"
    assert "no-store" in response.headers["cache-control"]


@pytest.mark.parametrize(
    "state,error",
    [
        ("PUBLISHED", social.Unknown),
        ("IN_PROGRESS", social.Wait),
        ("ERROR", social.ProviderError),
        ("EXPIRED", social.ProviderError),
        ("UNRECOGNIZED", social.Unknown),
    ],
)
def test_container_guard(monkeypatch, state, error):
    def read(a, path, method="GET", **kwargs):
        assert method == "GET" and path == "existing"
        return {
            "status_code": state,
            "status": "https://private.invalid/?sig=sensitive",
        }

    monkeypatch.setattr(social, "graph", read)
    with pytest.raises(error) as exc:
        social.instagram_container_ready(None, "existing")
    assert "sensitive" not in str(exc.value)


def test_instagram_poll_deadline(client, locked_accounts, monkeypatch):
    with Session.begin() as db:
        a = db.query(Account).filter_by(platform="Instagram").one()
        a.permissions = "instagram_content_publish"
        a.token = config.seal("local-test")
        aid = a.id
    client.post(
        "/posts", json={**locked_accounts, "accounts": [aid], "intent": "now"}
    ).raise_for_status()

    def pending(a, path, method="GET", **kwargs):
        assert path == "existing" and method == "GET"
        return {"status_code": "IN_PROGRESS"}

    monkeypatch.setattr(social, "graph", pending)
    with Session.begin() as db:
        p = db.query(Publication).one()
        p.container = "existing"
        job = db.query(Job).filter_by(kind="publish").one()
        job.attempts = social.IG_MAX_CHECKS
        jobs.finish(db, job)
        assert p.status == job.state == "Failed" and "timed out" in p.error
        assert p.container == "existing" and not p.published


def test_instagram_copy_has_separate_signature(client):
    import av
    from urllib.parse import urlsplit
    from app.services.reel_source import prepare
    from uuid import uuid4

    name = uuid4().hex + ".mp4"
    src = config.MEDIA / name
    with av.open(str(src), "w") as out:
        stream = out.add_stream("libx264", rate=30)
        stream.width = stream.height = 64
        stream.pix_fmt = "yuv420p"
        for i in range(95):
            frame = av.VideoFrame(64, 64, "yuv420p")
            frame.pts = i
            for plane in frame.planes:
                plane.update(bytes(plane.buffer_size))
            for pkt in stream.encode(frame):
                out.mux(pkt)
        for pkt in stream.encode():
            out.mux(pkt)
    original = src.read_bytes()
    with Session.begin() as db:
        item = Media(file=name, kind="video")
        db.add(item)
    target = prepare(name)
    assert target != src and original == src.read_bytes()
    data = target.read_bytes()
    assert b"elst" not in data and data.index(b"moov") < data.index(b"mdat")
    url = urlsplit(social.instagram_source_url(item, True))
    path = url.path + "?" + url.query
    r = client.get(path)
    assert r.status_code == 200 and r.content == data
    assert "no-store" in r.headers["cache-control"]
    assert client.get(path.replace("&reel=true", "")).status_code == 403
    assert client.get(path, headers={"Range": "bytes=0-15"}).status_code == 206
