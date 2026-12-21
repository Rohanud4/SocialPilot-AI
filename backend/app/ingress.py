"""Tunnel endpoint. Forward only signed webhook traffic, OAuth redirects and signed assets."""

import re

import httpx
from fastapi import FastAPI, Request, Response
from starlette.responses import PlainTextResponse, StreamingResponse
from starlette.background import BackgroundTask

app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)


@app.get("/ready")
def ready():
    return {"service": "SocialPilot webhook gateway"}


@app.api_route("/{path:path}", methods=["GET", "HEAD", "POST"])
async def proxy(path: str, request: Request):
    if request.method in ("GET", "HEAD") and re.fullmatch(
        r"assets/[a-f0-9]{32}\.(jpg|mp4)", path
    ):
        client = httpx.AsyncClient(timeout=45, trust_env=False)
        headers = (
            {"range": request.headers["range"]} if "range" in request.headers else {}
        )
        try:
            upstream = client.build_request(
                request.method,
                "http://127.0.0.1:8000/" + path,
                params=request.query_params,
                headers=headers,
            )
            r = await client.send(upstream, stream=True)
        except httpx.HTTPError:
            await client.aclose()
            return PlainTextResponse("Backend unavailable", 503)
        return StreamingResponse(
            r.aiter_raw(),
            status_code=r.status_code,
            headers={
                k: v
                for k, v in r.headers.items()
                if k
                in {
                    "content-type",
                    "content-length",
                    "accept-ranges",
                    "content-range",
                    "cache-control",
                    "x-content-type-options",
                }
            },
            background=BackgroundTask(client.aclose),
        )
    if not (
        path in {"webhooks/meta", "webhooks/whatsapp"}
        or request.method == "GET"
        and (path in {"oauth/callback", "health"})
    ):
        return Response(status_code=404)
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 2_000_000:
            return Response(status_code=413)
    try:
        async with httpx.AsyncClient(timeout=45, trust_env=False) as client:
            r = await client.request(
                request.method,
                "http://127.0.0.1:8000/" + path,
                params=request.query_params,
                headers={
                    "x-hub-signature-256": request.headers.get(
                        "x-hub-signature-256", ""
                    )
                },
                content=bytes(raw),
            )
    except httpx.HTTPError:
        return PlainTextResponse("Backend unavailable", 503)
    return Response(
        r.content,
        r.status_code,
        headers={
            k: v
            for k, v in r.headers.items()
            if k
            in {"content-type", "location", "cache-control", "x-content-type-options"}
        },
    )
