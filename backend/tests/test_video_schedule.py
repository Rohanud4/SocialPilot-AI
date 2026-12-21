import io
import time
from datetime import datetime, timedelta, timezone
from importlib import import_module

import av
import pytest
from app import models
from app.models import Account, Job, Post, Publication, Session
from app.workers import jobs


def mp4():
    data = io.BytesIO()
    with av.open(data, "w", format="mp4") as container:
        stream = container.add_stream("mpeg4", rate=24)
        stream.width = stream.height = 64
        stream.pix_fmt = "yuv420p"
        frame = av.VideoFrame(64, 64, "yuv420p")
        for plane in frame.planes:
            plane.update(bytes(plane.buffer_size))
        for packet in stream.encode(frame) + stream.encode():
            container.mux(packet)
    return data.getvalue()


def upload(client):
    r = client.post("/media", files={"file": ("test.mp4", mp4(), "video/mp4")})
    assert r.status_code == 200 and r.json()["kind"] == "video"
    return r.json()["id"]


def test_video_future_ist_and_retry(client):
    due = (
        datetime.now(timezone(timedelta(hours=5, minutes=30))) + timedelta(days=1)
    ).replace(microsecond=0)
    body = dict(
        accounts=[1, 2, 3],
        media=upload(client),
        request="video",
        title="Test",
        due=due.isoformat(),
    )
    assert client.post("/posts", json=body).status_code == 200
    assert client.post("/posts", json=body).json()["duplicate"]
    jobs.tick()
    with Session() as db:
        assert db.query(Post).count() == 1
        assert db.query(Job).count() == 3
        for j in db.query(Job):
            assert (
                j.due == due.astimezone(timezone.utc).isoformat()
                and j.state == "Queued"
            )


@pytest.mark.parametrize(
    "due", ["2020-02-01T09:00+05:30", "2030-01-01T01:01", "bad-date"]
)
def test_bad_time(client, due):
    r = client.post(
        "/posts", json=dict(accounts=[2], caption="Test", due=due, hold=True)
    )
    assert r.status_code == 422
    with Session() as db:
        assert not db.query(Post).count() and not db.query(Job).count()


def test_large_video_round_trip(client):
    # Add a standard MP4 free-space box to exercise the >10 MiB upload path.
    size = 12 * 1024 * 1024
    video = mp4() + size.to_bytes(4, "big") + b"free" + bytes(size - 8)
    r = client.post("/media", files={"file": ("large.mp4", video, "video/mp4")})
    assert r.status_code == 200 and r.json()["kind"] == "video"
    assert client.get(f"/media/{r.json()['id']}").content == video


def test_video_corrupt(client):
    fake = b"0000ftypisommoovvide"
    assert (
        client.post(
            "/media", files={"file": ("bad.mp4", fake, "video/mp4")}
        ).status_code
        == 422
    )


def test_locked_video(client, monkeypatch):
    routes = import_module("app.routes.api")
    monkeypatch.setattr(routes, "DEMO", False)
    monkeypatch.setattr(routes, "approved", lambda k: False)
    monkeypatch.setattr(models, "DEMO", False)
    with Session.begin() as db:
        a = db.get(Account, 3)
        a.demo = False
        a.token = "mock"
    body = dict(
        accounts=[3], media=upload(client), title="Example", request="hold-video"
    )
    assert client.post("/posts", json=body).status_code == 403
    assert client.post("/posts", json={**body, "hold": True}).status_code == 200
    assert client.post("/posts/1", json={"action": "Approve"}).status_code == 403
    assert (
        client.post(
            "/posts/1", json={"action": "Change time", "text": "2020-01-01T12:00+05:30"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/posts/1", json={"action": "Change time", "text": "2099-01-01T12:00+05:30"}
        ).status_code
        == 200
    )
    with Session() as db:
        assert (
            db.get(Publication, 1).status == "Awaiting approval"
            and not db.query(Job).count()
        )
    monkeypatch.setattr(routes, "approved", lambda k: k == "publish")
    assert client.post("/posts/1", json={"action": "Approve"}).status_code == 403
    with Session.begin() as db:
        db.get(
            Account, 3
        ).permissions = "https://www.googleapis.com/auth/youtube.upload"
    assert client.post("/posts/1", json={"action": "Approve"}).status_code == 200
    assert client.post("/posts/1", json={"action": "Approve"}).status_code == 409
    with Session() as db:
        assert db.query(Job).count() == 1


def test_video_worker_clock(client):
    assert client.post(
        "/posts", json=dict(accounts=[3], title="Test", media=upload(client))
    ).is_success
    scheduler = jobs.scheduler()
    try:
        for _ in range(60):
            time.sleep(0.1)
            with Session() as db:
                if db.get(Job, 1).state == "Done":
                    assert db.get(Publication, 1).status == "Simulated"
                    return
        pytest.fail("Worker did not pick up the test video")
    finally:
        scheduler.shutdown()
