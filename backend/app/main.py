import logging
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from time import monotonic

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.exc import IntegrityError

from app.core.config import DEMO, ORIGIN, env
from app.integrations.oauth import api
from app.integrations.social import ProviderError, Unknown, Wait
from app.services.samples import samples
from app.services.security import seed
from app.routes import crm  # noqa: F401
from app.routes import comment_cases  # noqa: F401
from app.routes import customer_history  # noqa: F401
from app.webhooks import meta  # noqa: F401
from app.workers.jobs import expire, scheduler


@asynccontextmanager
async def lifespan(app):
    seed()
    samples()
    expire()
    sched = scheduler()
    app.state.scheduler = sched
    yield
    sched.shutdown(wait=False)


def frontend_origins(origin: str, demo: bool, local_dashboard: str = "") -> set[str]:
    allowed = {origin.rstrip("/")}
    if demo:
        # Next dev uses 3001 when the compiled dashboard occupies 3000.
        allowed.update(
            f"http://{host}:{port}"
            for host in ("localhost", "127.0.0.1", "[::1]")
            for port in (3000, 3001)
        )
    elif local_dashboard:
        local = {
            f"http://{host}:{port}"
            for host in ("localhost", "127.0.0.1")
            for port in (3000, 3001)
        }
        if origin.rstrip("/") in local and local_dashboard in local:
            allowed.add(local_dashboard)
            # Next binds to IPv4 on the primary port when 3000 is free.
            if origin.rstrip("/") == "http://localhost:3000" and local_dashboard == "http://127.0.0.1:3001":
                allowed.add("http://127.0.0.1:3000")
    return allowed


allowed_origins = frontend_origins(ORIGIN, DEMO, env("LOCAL_DASHBOARD_URL", ""))
app = FastAPI(title="SocialPilot AI", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(allowed_origins),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["Content-Type", "Authorization"],
)
app.include_router(api)
hits = defaultdict(deque)

LEGAL_PUBLIC = Path(__file__).resolve().parents[2] / "legal-site" / "public"


@app.api_route("/privacy-policy", methods=["GET", "HEAD"])
@app.api_route("/terms-of-service", methods=["GET", "HEAD"])
@app.api_route("/data-deletion", methods=["GET", "HEAD"])
async def legal_page(request: Request):
    page = LEGAL_PUBLIC / (request.url.path.lstrip("/") + ".html")
    if not page.is_file():
        raise HTTPException(status_code=404, detail="Legal page unavailable")
    return FileResponse(page, media_type="text/html")


@app.middleware("http")
async def protect(req: Request, call_next):
    origin = req.headers.get("origin")
    if (
        req.method in {"POST", "PUT"}
        and origin is not None
        and origin not in allowed_origins
        and origin != str(req.base_url).rstrip("/")
    ):
        return JSONResponse({"detail": "Origin denied"}, 403)
    q = hits[req.client.host]
    t = monotonic()
    while q and q[0] < t - 60:
        q.popleft()
    if len(q) >= 360:
        return JSONResponse({"detail": "Rate limited"}, 429)
    q.append(t)
    res = await call_next(req)
    if req.method == "POST" and req.url.path in (
        "/webhooks/meta",
        "/webhooks/whatsapp",
    ):
        logging.getLogger("uvicorn.error").info(
            "POST %s status=%d signature=%s receipt=%s duplicate=%s",
            req.url.path,
            res.status_code,
            getattr(req.state, "signature_status", "unchecked"),
            getattr(req.state, "receipt", "-"),
            getattr(req.state, "duplicate", False),
        )
    res.headers["Cache-Control"] = "no-store"
    res.headers["X-Content-Type-Options"] = "nosniff"
    return res


@app.exception_handler(IntegrityError)
async def conflict(req, exc):
    return JSONResponse({"detail": "Conflicting or invalid record"}, 409)


@app.exception_handler(ProviderError)
@app.exception_handler(Wait)
@app.exception_handler(Unknown)
async def provider_error(req, exc):
    return JSONResponse({"detail": str(exc)}, 502)


@app.get("/health")
def health():
    return {"status": "ok", "demo": DEMO}


@app.get("/health/scheduler")
def scheduler_health():
    sched = getattr(app.state, "scheduler", None)
    from app.workers.youtube_pacing import status
    from app.workers.meta_dm import health as dm_health, subscription_status

    job = sched.get_job("dispatch") if sched and sched.running else None
    yt = sched.get_job("youtube_comments") if job else None
    return {
        "running": bool(job and job.next_run_time),
        "youtube_worker": bool(yt and yt.next_run_time),
        "dm_worker": bool(job and sched.get_job("meta_dm_fallback")),
        "dm_polls": dm_health(),
        "meta_callback_matches": subscription_status.copy(),
        "youtube_polls": status(),
        "next": job.next_run_time.isoformat() if job and job.next_run_time else None,
    }
