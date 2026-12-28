"""Local reset watermark for provider history imports and delayed events."""
from datetime import datetime

from app.models import Audit

MARKER = "Local interaction reset watermark"


def accepts(db, stamp):
    row = db.query(Audit).filter_by(action=MARKER).order_by(Audit.id.desc()).first()
    if not row:
        return True
    try:
        return datetime.fromisoformat(stamp) > datetime.fromisoformat(row.detail)
    except (TypeError, ValueError):
        return False
