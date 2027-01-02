"""Read-only plain text after re-projection of a task or an actor's own source pins.

Neither the document key nor the destination comes from a URL supplied by a model.
No external document requests, rendering of links, OCR or writes on this path.
"""
import re

from fastapi import HTTPException

from ..ai_platform.data_safety import redact
from ..models import ArchiveDocument, FeatureSpec
from ..models.business_rules import RuleVersion
from ..models.knowledge import EnterpriseSource
from . import product_citations


def unavailable():
    return HTTPException(404, "暂无可核对的同版正文，请检查资料版本和查看权限。",
                         headers={"Cache-Control": "private, no-store"})


def _safe(text):
    return re.sub(r"(?:[a-z]+://|/(?:Users|home|private|var)/)\S+", "[地址]", redact(text), flags=re.I)


def preview(item, body, *, start=0, partial=False):
    """Return a safe text offset for the browser, including long single-line documents."""
    if not body or not body.strip():
        raise unavailable()
    text = _safe(body)
    if not text.strip():
        raise unavailable()
    # Redaction may change the number of characters before the match. Only use
    # independently masked prefixes for coordinates, never concatenate them.
    offset = None
    if 0 <= start < len(body):
        prefix = _safe(body[:start]) if start else ""
        if text.startswith(prefix) and len(prefix) < len(text):
            offset = len(prefix.encode("utf-16-le")) // 2
    return dict(title=item["title"], revision=item.get("revision"), location=item.get("location", ""),
                body_text=text, offset=offset, partial=partial)


def reference(db, ref, item):
    """Call only with a server pin freshly resolved by activity_sources or process_sources."""
    if ref.startswith("guide:"):
        return preview(item, item["body_text"])
    parts = ref.split(":")
    sid = int(parts[1])
    if ref.startswith("ek:"):
        source = db.query(EnterpriseSource.id, EnterpriseSource.revision).filter_by(
            id=sid, revision=int(parts[2]), status="active").first()
        if not source:
            raise unavailable()
        body, line = product_citations.snapshot(db, source, ref)
        start = sum(len(s) for s in body.splitlines(keepends=True)[:line-1])
        return preview(item, body, start=start)
    if ref.startswith("br:"):
        body = db.query(RuleVersion.content).filter_by(
            rule_id=sid, number=int(parts[2]), allow_ai=True, retired_at=None).scalar()
    elif ref.startswith("archive:"):
        from ..ai_platform.activity_sources import archive_pin
        doc = db.query(ArchiveDocument).filter_by(id=sid).first()
        if not doc or archive_pin(doc) != ref:
            raise unavailable()
        body = doc.body_text
    elif ref.startswith("prior:"):
        from ..ai_platform.activity_sources import editor_pin
        from .feature_prd import for_ai
        doc = db.query(FeatureSpec).filter_by(id=sid).first()
        if not doc or editor_pin(doc, prior=True) != ref:
            raise unavailable()
        body = for_ai(doc.current_prd or "")
    else:
        raise unavailable()
    return preview(item, body)
