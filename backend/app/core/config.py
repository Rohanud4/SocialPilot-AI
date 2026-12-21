import os
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
if not os.getenv("PILOT_TESTING"):
    load_dotenv(ROOT / ".env")
    load_dotenv(ROOT.parent / ".env")
env = os.getenv
mode = env("DEMO_MODE", "true").strip().lower()
if mode not in {"true", "false"}:
    raise RuntimeError("Set DEMO_MODE to true or false")
DEMO = mode == "true"
URL = env("DATABASE_URL") or "sqlite:///" + str(ROOT / "socialpilot.db")
if not DEMO and not env("DATABASE_URL"):
    raise RuntimeError("Set live DATABASE_URL")
if URL.startswith("postgresql://"):
    URL = URL.replace("postgresql://", "postgresql+psycopg://", 1)
if URL.startswith("sqlite:///") and URL != "sqlite:///:memory:":
    URL = "sqlite:///" + str((ROOT / URL.removeprefix("sqlite:///")).resolve())
ORIGIN = env("FRONTEND_URL", "http://localhost:3000").rstrip("/")
BACKEND = (env("BACKEND_URL") or "http://localhost:8000").rstrip("/")
BASE = (env("PUBLIC_WEBHOOK_URL") or env("PUBLIC_API_URL") or BACKEND).rstrip("/")
MEDIA_BASE = (env("PUBLIC_MEDIA_URL") or BASE).rstrip("/")


def approved(kind):
    return (
        not DEMO
        and env(
            "ALLOW_"
            + {
                "publish": "PUBLISH",
                "reply": "REPLIES",
                "moderate": "MODERATION",
                "notify": "WHATSAPP",
            }[kind],
            "false",
        ).lower()
        == "true"
    )


MEDIA = Path(env("MEDIA_ROOT") or ROOT / "media")
MEDIA.mkdir(exist_ok=True)
key = env("ENCRYPTION_KEY")
if not key:
    if not DEMO:
        raise RuntimeError("Set ENCRYPTION_KEY")
    path = ROOT / "local.key"
    if not path.exists():
        path.write_bytes(Fernet.generate_key())
    key = path.read_bytes()
cipher = Fernet(key)


def seal(s):
    return cipher.encrypt(s.encode()).decode() if s else ""


def reveal(s):
    return cipher.decrypt(s.encode()).decode() if s else ""


SECRET = env("JWT_SECRET") or (key.decode() if isinstance(key, bytes) else key)
if not DEMO:
    invalid = [
        name
        for name, length in (
            ("JWT_SECRET", 32),
            ("ADMIN_PASSWORD", 12),
            ("EMPLOYEE_PASSWORD", 12),
        )
        if (name != "EMPLOYEE_PASSWORD" or env(name))
        and len(env(name, "").strip()) < length
    ]
    try:
        public = urlsplit(BASE)
        secure = (
            public.scheme == "https"
            and public.hostname
            and not public.username
            and not public.password
            and not public.query
            and not public.fragment
            and not public.path
            and (public.port is None or public.port > 0)
        )
    except ValueError:
        secure = False
    if not secure and BASE not in ("http://localhost:8000", "http://127.0.0.1:8000"):
        invalid.append("PUBLIC_WEBHOOK_URL (HTTPS origin)")
    if invalid:
        raise RuntimeError("Invalid live settings: " + ", ".join(invalid))
