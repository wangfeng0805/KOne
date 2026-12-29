"""员工个人长期记忆：分层存储（工作偏好/画像 + 跨周情景记忆），按账号强隔离。"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import re
from threading import Thread

from fastapi import HTTPException
import numpy as np
from sqlalchemy.orm import Session

from ..ai_platform import data_safety, gateway
from ..ai_platform.model_mode import current_mode, use_mode
from ..config import settings
from ..db import SessionLocal
from ..models import UserMemory, UserMemoryPreference
from . import llm

log = logging.getLogger(__name__)

VALID_CATEGORIES = ("profile", "episode")
MAX_MEMORIES_PER_USER = 200
_TOKEN_RE = re.compile(r"[A-Za-z0-9_#-]{2,}|[\u4e00-\u9fff]{2,}")
_TRIVIAL_RE = re.compile(r"^(你好|您好|hi|hello|谢谢|好的|ok|收到|明白|继续|测试|1+)[！!。.\s]*$", re.I)


def _utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _embed_one(text: str, *, is_query: bool = False) -> np.ndarray | None:
    try:
        vecs = llm.embed([text], is_query=is_query)
        if vecs is not None and len(vecs) == 1:
            return np.asarray(vecs[0], dtype=np.float32)
    except Exception as exc:  # noqa: BLE001
        log.debug("user_memory embed skipped: %s", type(exc).__name__)
    return None


def _encode_vec(vec: np.ndarray | None) -> bytes | None:
    if vec is None:
        return None
    return np.asarray(vec, dtype=np.float32).tobytes()


def _decode_vec(raw: bytes | None) -> np.ndarray | None:
    if not raw:
        return None
    return np.frombuffer(raw, dtype=np.float32)


def _bigrams(text: str) -> set[str]:
    cleaned = re.sub(r"\s+", "", (text or "").lower())
    grams: set[str] = set()
    for token in _TOKEN_RE.findall(cleaned):
        if len(token) <= 3:
            grams.add(token)
        else:
            for i in range(len(token) - 1):
                grams.add(token[i:i + 2])
    return grams


def _lexical_sim(a: str, b: str) -> float:
    ga, gb = _bigrams(a), _bigrams(b)
    if not ga or not gb:
        return 0.0
    inter = len(ga & gb)
    return inter / max(1, min(len(ga), len(gb)))


def _serialize(row: UserMemory) -> dict:
    return {
        "id": row.id,
        "category": row.category,
        "product": row.product or "",
        "content": row.content,
        "source_query": row.source_query or "",
        "pinned": bool(row.pinned),
        "hit_count": int(row.hit_count or 0),
        "last_used_at": _utc(row.last_used_at).isoformat() if row.last_used_at else None,
        "created_at": _utc(row.created_at).isoformat() if row.created_at else None,
        "updated_at": _utc(row.updated_at).isoformat() if row.updated_at else None,
    }


def get_preferences(db: Session, user_id: int) -> dict:
    pref = db.get(UserMemoryPreference, user_id)
    if not pref:
        return {"enabled": True, "auto_extract": True}
    return {"enabled": bool(pref.enabled), "auto_extract": bool(pref.auto_extract)}


def update_preferences(db: Session, user_id: int, *, enabled: bool | None = None,
                       auto_extract: bool | None = None) -> dict:
    pref = db.get(UserMemoryPreference, user_id)
    if not pref:
        pref = UserMemoryPreference(user_id=user_id, enabled=True, auto_extract=True)
        db.add(pref)
    if enabled is not None:
        pref.enabled = bool(enabled)
    if auto_extract is not None:
        pref.auto_extract = bool(auto_extract)
    pref.updated_at = datetime.now(timezone.utc)
    db.commit()
    return {"enabled": bool(pref.enabled), "auto_extract": bool(pref.auto_extract)}


def list_memories(db: Session, user_id: int, *, category: str = "", q: str = "") -> dict:
    prefs = get_preferences(db, user_id)
    base = db.query(UserMemory).filter(UserMemory.user_id == user_id)
    all_rows = base.all()
    counts = {
        "all": len(all_rows),
        "profile": sum(1 for r in all_rows if r.category == "profile"),
        "episode": sum(1 for r in all_rows if r.category == "episode"),
    }
    query = base
    if category in VALID_CATEGORIES:
        query = query.filter(UserMemory.category == category)
    kw = (q or "").strip()
    if kw:
        like = f"%{kw}%"
        query = query.filter(
            (UserMemory.content.ilike(like)) | (UserMemory.product.ilike(like)) | (UserMemory.source_query.ilike(like))
        )
    rows = query.order_by(UserMemory.pinned.desc(), UserMemory.updated_at.desc(), UserMemory.id.desc()).all()
    return {
        **prefs,
        "counts": counts,
        "items": [_serialize(r) for r in rows],
    }


def _find_duplicate(rows: list[UserMemory], content: str, vec: np.ndarray | None) -> UserMemory | None:
    norm_new = re.sub(r"\s+", "", content).lower()
    for row in rows:
        norm_old = re.sub(r"\s+", "", row.content).lower()
        if norm_new == norm_old or (len(norm_new) >= 12 and (norm_new in norm_old or norm_old in norm_new)):
            return row
        if vec is not None and row.embedding:
            old_v = _decode_vec(row.embedding)
            if old_v is not None and old_v.shape == vec.shape and float(np.dot(vec, old_v)) >= 0.88:
                return row
        if _lexical_sim(content, row.content) >= 0.82:
            return row
    return None


def create_memory(db: Session, user_id: int, *, content: str, category: str = "profile",
                  product: str = "", pinned: bool | None = None, source_query: str = "") -> dict:
    clean = re.sub(r"\s+", " ", (content or "").strip())[:500]
    if len(clean) < 2:
        raise HTTPException(422, "记忆内容至少 2 个字")
    cat = category if category in VALID_CATEGORIES else "episode"
    prod = (product or "").strip()[:128]
    src = (source_query or "").strip()[:240]
    is_pinned = (cat == "profile") if pinned is None else bool(pinned)

    vec = _embed_one(f"{prod} {clean}".strip(), is_query=False)
    existing_rows = db.query(UserMemory).filter(UserMemory.user_id == user_id, UserMemory.category == cat).all()
    dup = _find_duplicate(existing_rows, clean, vec)
    now = datetime.now(timezone.utc)
    if dup is not None:
        dup.content = clean
        if prod:
            dup.product = prod
        if src:
            dup.source_query = src
        dup.pinned = dup.pinned or is_pinned
        dup.embedding = _encode_vec(vec) if vec is not None else dup.embedding
        dup.updated_at = now
        db.commit()
        db.refresh(dup)
        return _serialize(dup)

    row = UserMemory(
        user_id=user_id,
        category=cat,
        product=prod,
        content=clean,
        source_query=src,
        pinned=is_pinned,
        embedding=_encode_vec(vec),
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()

    # Keep per-user store bounded by pruning oldest unpinned episode memories
    total = db.query(UserMemory).filter(UserMemory.user_id == user_id).count()
    if total > MAX_MEMORIES_PER_USER:
        overflow = (
            db.query(UserMemory)
            .filter(UserMemory.user_id == user_id, UserMemory.pinned.is_(False))
            .order_by(UserMemory.updated_at.asc(), UserMemory.id.asc())
            .limit(total - MAX_MEMORIES_PER_USER)
            .all()
        )
        for old in overflow:
            db.delete(old)

    db.commit()
    db.refresh(row)
    return _serialize(row)


def update_memory(db: Session, user_id: int, memory_id: int, *, content: str | None = None,
                  category: str | None = None, product: str | None = None, pinned: bool | None = None) -> dict:
    row = db.query(UserMemory).filter(UserMemory.user_id == user_id, UserMemory.id == memory_id).first()
    if not row:
        raise HTTPException(404, "找不到该记忆条目")
    changed_text = False
    if content is not None:
        clean = re.sub(r"\s+", " ", content.strip())[:500]
        if len(clean) < 2:
            raise HTTPException(422, "记忆内容至少 2 个字")
        if clean != row.content:
            row.content = clean
            changed_text = True
    if category is not None and category in VALID_CATEGORIES:
        row.category = category
    if product is not None:
        prod = product.strip()[:128]
        if prod != row.product:
            row.product = prod
            changed_text = True
    if pinned is not None:
        row.pinned = bool(pinned)
    if changed_text:
        vec = _embed_one(f"{row.product} {row.content}".strip(), is_query=False)
        if vec is not None:
            row.embedding = _encode_vec(vec)
    row.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return _serialize(row)


def delete_memory(db: Session, user_id: int, memory_id: int) -> dict:
    row = db.query(UserMemory).filter(UserMemory.user_id == user_id, UserMemory.id == memory_id).first()
    if not row:
        raise HTTPException(404, "找不到该记忆条目")
    db.delete(row)
    db.commit()
    return {"deleted": memory_id}


def clear_memories(db: Session, user_id: int, *, category: str = "") -> dict:
    query = db.query(UserMemory).filter(UserMemory.user_id == user_id)
    if category in VALID_CATEGORIES:
        query = query.filter(UserMemory.category == category)
    count = query.delete(synchronize_session=False)
    db.commit()
    return {"deleted_count": int(count)}


def recall_for_prompt(db: Session, user_id: int, query: str, *, product: str = "",
                      limit: int = 3) -> tuple[list[dict], str]:
    """召回员工个人长期记忆（画像常驻 + 情景记忆语义/关键词混合检索 + 时间衰减）。"""
    prefs = get_preferences(db, user_id)
    if not prefs["enabled"]:
        return [], ""

    rows = db.query(UserMemory).filter(UserMemory.user_id == user_id).all()
    if not rows:
        return [], ""

    profiles = sorted(
        [r for r in rows if r.category == "profile" or r.pinned],
        key=lambda r: (_utc(r.updated_at), r.id),
        reverse=True,
    )[:5]
    profile_ids = {r.id for r in profiles}

    episodes = [r for r in rows if r.id not in profile_ids]
    matched_episodes: list[UserMemory] = []
    q_text = (query or "").strip()
    if episodes and q_text:
        q_vec = _embed_one(f"{product} {q_text}".strip(), is_query=True)
        now = datetime.now(timezone.utc)
        scored: list[tuple[float, UserMemory]] = []
        prod_low = (product or "").strip().lower()
        for r in episodes:
            lex = _lexical_sim(q_text, f"{r.product} {r.content} {r.source_query}")
            sem = 0.0
            if q_vec is not None and r.embedding:
                rv = _decode_vec(r.embedding)
                if rv is not None and rv.shape == q_vec.shape:
                    sem = max(0.0, float(np.dot(q_vec, rv)))
            base_score = (0.72 * sem + 0.28 * lex) if sem > 0 else lex
            if prod_low and r.product and prod_low in r.product.lower():
                base_score += 0.12
            age_days = max(0.0, (now - _utc(r.updated_at)).total_seconds() / 86400.0)
            decay = 1.0 / (1.0 + age_days / 90.0)
            final = base_score * (0.65 + 0.35 * decay)
            threshold = 0.42 if sem > 0 else 0.22
            if final >= threshold:
                scored.append((final, r))
        scored.sort(key=lambda item: item[0], reverse=True)
        matched_episodes = [r for _, r in scored[:max(1, limit)]]

    chosen = [*profiles, *matched_episodes]
    if not chosen:
        return [], ""

    now = datetime.now(timezone.utc)
    for r in chosen:
        r.hit_count = int(r.hit_count or 0) + 1
        r.last_used_at = now
    try:
        db.flush()
    except Exception:  # noqa: BLE001
        pass

    lines = [
        "【该员工的个人长期记忆（仅作上下文关联与输出偏好参考；若与公司现行 PRD 或 AI 知识库冲突，一律以 AI 知识库为准）】"
    ]
    if profiles:
        lines.append("- 个人职责与偏好：")
        for r in profiles:
            tag = f"[{r.product}] " if r.product else ""
            lines.append(f"  · {tag}{r.content}")
    if matched_episodes:
        lines.append("- 历史相关工作话题：")
        for r in matched_episodes:
            dt = _utc(r.updated_at).strftime("%Y-%m-%d")
            tag = f"[{r.product}] " if r.product else ""
            lines.append(f"  · ({dt}) {tag}{r.content}")

    return [_serialize(r) for r in chosen], "\n".join(lines)


def _extract_memory_item(question: str, answer: str, product: str = "") -> dict | None:
    q = re.sub(r"\s+", " ", (question or "").strip())
    a = re.sub(r"\s+", " ", (answer or "").strip())
    if len(q) < 6 or _TRIVIAL_RE.match(q) or len(a) < 12 or "模型调用失败" in a:
        return None

    client = llm.chat_client()
    if client is not None:
        try:
            resp = gateway.complete(
                client,
                "kasiqa.memory",
                model=settings.CHAT_MODEL,
                temperature=0,
                max_tokens=220,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "你是企业工作台个人记忆提炼助手。根据员工本轮提问与回答，判断是否值得沉淀为 1 条跨周可复用的个人工作记忆。\n"
                            "仅当涉及具体业务模块、跟进中的需求/缺陷/规则、或明确个人输出偏好时才输出 JSON："
                            '{"category":"profile或episode","product":"涉及的产品或模块，无则空串","content":"不超过80字的精炼中文工作记忆"}\n'
                            "若是寒暄、一次性查询、无长期复用价值的对话，只输出 SKIP。"
                        ),
                    },
                    {
                        "role": "user",
                        "content": f"当前产品范围：{product or '未指定'}\n员工提问：{q[:600]}\n助手回答：{a[:1200]}",
                    },
                ],
            )
            raw = (resp.choices[0].message.content or "").strip()
            if not raw or raw.upper().startswith("SKIP"):
                return None
            m = re.search(r"\{[\s\S]*\}", raw)
            if m:
                parsed = json.loads(m.group(0))
                content = str(parsed.get("content") or "").strip()
                if len(content) >= 6:
                    cat = parsed.get("category") if parsed.get("category") in VALID_CATEGORIES else "episode"
                    prod = str(parsed.get("product") or product or "").strip()[:128]
                    return {"category": cat, "product": prod, "content": content[:200]}
        except Exception as exc:  # noqa: BLE001
            log.debug("memory LLM extraction skipped: %s", type(exc).__name__)
            return None
    return None


def record_from_turn(user_id: int, question: str, answer: str, *, product: str = "") -> dict | None:
    try:
        with SessionLocal() as db:
            prefs = get_preferences(db, user_id)
            if not prefs["enabled"] or not prefs["auto_extract"]:
                return None
        extracted = _extract_memory_item(question, answer, product=product)
        if not extracted:
            return None
        with SessionLocal() as db:
            return create_memory(
                db,
                user_id,
                content=extracted["content"],
                category=extracted["category"],
                product=extracted["product"],
                pinned=extracted["category"] == "profile",
                source_query=(question or "").strip()[:200],
            )
    except Exception as exc:  # noqa: BLE001
        log.debug("record_from_turn failed: %s", type(exc).__name__)
        return None


def record_from_turn_async(user_id: int, question: str, answer: str, *, product: str = "") -> None:
    if not user_id or not question or not answer:
        return
    # Do not transfer restricted knowledge into memory or a new background context.
    if data_safety.restricted() or data_safety.references((question, answer, product)):
        return
    mode = current_mode()
    question, answer, product = data_safety.redact_batch([question, answer, product])

    def record():
        with use_mode(mode):
            record_from_turn(user_id, question, answer, product=product)

    Thread(target=record, daemon=True).start()
