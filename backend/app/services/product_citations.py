"""Open only the text approved for a live product citation, never an arbitrary archive."""
from hashlib import sha256
import re

from fastapi import HTTPException
from sqlalchemy.orm import undefer

from ..ai_platform.registry import roles, visible
from ..models import ArchiveDocument, EnterprisePassage, EnterpriseSource, User
from . import archive_knowledge, enterprise, knowledge_acl, object_storage


def _authorized(db, user, pid, learn):
    if learn and user.role != "admin" and not roles(db, user):
        raise HTTPException(403, "需要授权岗位才能访问标准产品知识")
    agents = visible(db, user)
    if not learn and agents.get("product", {}).get("planned", True):
        raise HTTPException(403, "未开放产品知识助手")
    scope = enterprise._scope(None, "", "", "", True, space_id="*", standard_only=learn)
    row = (db.query(EnterpriseSource, EnterprisePassage.location).join(EnterprisePassage)
           .filter(EnterprisePassage.id == pid, *scope, knowledge_acl.source_filter(user, learn=learn))
           .populate_existing().first())
    if not row or not pid.startswith(f"ek:{row[0].id}:{row[0].revision}:"):
        raise HTTPException(404, "该引用已变更或不在授权范围内，请重新提问")
    from .auth import transfer_flags, TransferGrant
    can_download = transfer_flags(user, roles(db, user), db.get(TransferGrant, user.id))["download"]
    return row[0], row[1], can_download and not learn


def _archive(db, source):
    # 不能按标题或语雀占位地址猜测关联。归档正文和批注必须与获准版本完全一致。
    docs = (db.query(ArchiveDocument).options(undefer(ArchiveDocument.object_manifest))
            .filter_by(library_id=source.library_id, promoted_source_id=source.id)
            .filter(ArchiveDocument.status.in_(("verified", "partial_deprecated"))))
    for doc in docs:
        if source.url != f"https://www.yuque.com/archive/doc/{doc.id}" and source.url != archive_knowledge._archive_url(doc):
            continue
        approved = archive_knowledge.promoted_text(db, doc).strip()
        if sha256(f"{source.title}\n{approved}".encode()).hexdigest() == source.fingerprint:
            return doc, approved
    return None, ""


def _snapshot(db, source, pid):
    # 直连文档、评审版 PRD 或已更新的归档，只展示知识库中同一版本的已授权片段。
    prefix = f"ek:{source.id}:{source.revision}:"
    rows = (db.query(EnterprisePassage.id, EnterprisePassage.text).filter_by(source_id=source.id)
            .filter(EnterprisePassage.id.startswith(prefix)).all())
    rows.sort(key=lambda row: int(row.id[len(prefix):]))
    lines = []
    line = 1
    for item in rows:
        if item.id == pid:
            line = len(lines) + 1
        lines.extend(item.text.splitlines())
    return "\n".join(lines), line


def _read_oss(key, title, url, body, approved):
    try:
        text = object_storage.read_file(key).decode("utf-8").replace("\r\n", "\n")
    except (HTTPException, UnicodeDecodeError):
        return None
    # 同步导入的 Markdown 有额外的来源头。它及 :upload 附件都不在正文授权内。
    header = f"# {title}\n\n" + (f"> 来源：{url}\n\n" if url else "")
    if text != body:
        text = text.removeprefix(header)
    if text != body:
        return None
    # 部分废弃批注和图片核验结果也属于本次批准的文本。
    return text.strip() if text.strip() == approved else approved


def read(db, user, pid, learn):
    from ..ai_platform.data_safety import redact
    result, source_url = _read(db, user, pid, learn)
    for key in ("title", "location", "body_text"):
        result[key] = redact(result[key])
    result["zentao_links"] = enterprise.zentao_links(source_url, result["body_text"])
    return result


def _read(db, user, pid, learn):
    source, location, can_view_assets = _authorized(db, user, pid, learn)
    source_url = source.url
    result = dict(title=source.title, revision=source.revision, location=location, storage="本地知识快照")
    doc, approved = _archive(db, source)
    if not doc:
        result["body_text"], result["line"] = _snapshot(db, source, pid)
        return result, source_url

    match = re.search(r"第 (\d+) 行$", location)
    result.update(body_text=approved, line=int(match[1]) if match else 1)
    archive_id, library_id = doc.id, doc.library_id
    original = doc.object_manifest.get("") if isinstance(doc.object_manifest, dict) else None
    key = original.get("key") if isinstance(original, dict) else None
    if isinstance(key, str) and key.startswith("kone/v1/archive/"):
        # 对象存储可能较慢，释放读事务，返回前再核对岗位、授权和引用修订。
        uid, lock_version = user.id, source.lock_version
        db.commit()
        text = _read_oss(key, doc.title, doc.url, doc.body_text, approved)
        db.expire_all()
        actor = db.get(User, uid)
        if not actor:
            raise HTTPException(401, "登录已失效")
        current, _, can_view_assets = _authorized(db, actor, pid, learn)
        if current.lock_version != lock_version:
            raise HTTPException(409, "资料或授权已变化，请重新提问")
        if text is not None:
            result.update(body_text=text, storage="本地 OSS")
    if can_view_assets:
        result.update(archive_id=archive_id, library_id=library_id)
    return result, source_url
