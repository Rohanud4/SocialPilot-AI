def test_expired_google_grant_reopens_consent(client, monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    from app.integrations import oauth

    monkeypatch.setattr(oauth, "DEMO", False)
    for key in ["GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN"]:
        monkeypatch.setenv(key, "fixture")

    def expired(*args):
        raise oauth.InvalidToken("invalid_grant")

    monkeypatch.setattr(oauth, "manual_token", expired)
    result = client.post("/accounts/connect", json={"platform": "YouTube"})
    url = urlsplit(result.json()["url"])
    assert url.hostname == "accounts.google.com"
    params = parse_qs(url.query)
    assert params["prompt"] == ["consent"] and params["access_type"] == ["offline"]
    oauth.states.pop(params["state"][0])
