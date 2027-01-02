"""Open only the text approved for a live product citation, never an arbitrary archive."""
from hashlib import sha256
import re

from fastapi import HTTPException
from sqlalchemy.orm import undefer

from ..ai_platform.registry import roles, visible
from ..models import ArchiveDocument, EnterprisePassage, EnterpriseSource, FeaturePrdImage, User
from . import archive_knowledge, citation_media, enterprise, knowledge_acl, object_storage


def _authorized(db, user, pid, learn):
    if learn:
        if user.role != "admin" and not roles(db, user):
            raise HTTPException(403, "需要授权岗位才能访问标准产品知识")
    elif visible(db, user).get("product", {}).get("planned", True):
        raise HTTPException(403, "未开放产品知识助手")
    scope = enterprise._scope(None, "", "", "", True, space_id="*", standard_only=learn)
    row = (db.query(EnterpriseSource, EnterprisePassage.location).join(EnterprisePassage)
           .filter(EnterprisePassage.id == pid, *scope, knowledge_acl.source_filter(user, learn=learn))
           .populate_existing().first())
    if not row or not pid.startswith(f"ek:{row[0].id}:{row[0].revision}:"):
        raise HTTPException(404, "该引用已变更或不在授权范围内，请重新提问")
    return row


def _reload_actor(db, uid):
    db.expire_all()
    actor = db.get(User, uid)
    if not actor:
        raise HTTPException(401, "登录已失效")
    knowledge_acl.protect_session(db, actor)
    return actor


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


def snapshot(db, source, pid):
    # 直连文档、评审版 PRD 或已更新的归档，只展示知识库中同一版本的已授权片段。
    prefix = f"ek:{source.id}:{source.revision}:"
    rows = (db.query(EnterprisePassage.id, EnterprisePassage.text).filter_by(source_id=source.id)
            .filter(EnterprisePassage.id.startswith(prefix)).all())
    rows.sort(key=lambda row: int(row.id[len(prefix):]))
    lines = []
    line = None
    for item in rows:
        if item.id == pid:
            line = len(lines) + 1
        lines.extend(item.text.splitlines())
    if line is None:
        raise HTTPException(404, "引用段落已变更或不可用")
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
    result["images"] = [p for p in result["images"] if p["ref"] in result["body_text"]]
    result["zentao_links"] = enterprise.zentao_links(source_url, result["body_text"])
    return result


def _read(db, user, pid, learn):
    from .auth import transfer_flags, TransferGrant
    source, location = _authorized(db, user, pid, learn)
    result = dict(title=source.title, revision=source.revision, location=location, storage="本地知识快照")
    doc, approved = _archive(db, source)
    original = doc.object_manifest.get("") if doc and isinstance(doc.object_manifest, dict) else None
    key = original.get("key") if isinstance(original, dict) else None
    if isinstance(key, str) and key.startswith("kone/v1/archive/"):
        # 对象存储可能较慢，释放读事务，返回前再核对岗位、授权和引用修订。
        uid, lock_version, archive_id = user.id, source.lock_version, doc.id
        db.commit()
        text = _read_oss(key, doc.title, doc.url, doc.body_text, approved)
        user = _reload_actor(db, uid)
        source, _ = _authorized(db, user, pid, learn)
        if source.lock_version != lock_version:
            raise HTTPException(409, "资料或授权已变化，请重新提问")
        doc, approved = _archive(db, source)
        if doc and doc.id == archive_id and text is not None and text == approved:
            approved = text
            result.update(storage="本地 OSS")
    body, pictures = citation_media.collect(db, source, pid, learn, doc, approved)
    result["images"] = [picture.public(pid, learn, key) for key, picture in pictures.items()]
    if body:
        match = re.search(r"第 (\d+) 行$", location)
        result.update(body_text=body, line=int(match[1]) if match else 1)
    else:
        result["body_text"], result["line"] = snapshot(db, source, pid)
    if doc and not learn and transfer_flags(user, roles(db, user), db.get(TransferGrant, user.id))["download"]:
        result.update(archive_id=doc.id, library_id=doc.library_id)
    return result, source.url


def _picture(db, user, pid, learn, key):
    source, _ = _authorized(db, user, pid, learn)
    doc, approved = _archive(db, source)
    _, pictures = citation_media.collect(db, source, pid, learn, doc, approved, target=key)
    if key not in pictures:
        raise HTTPException(404, "引用配图不存在或已变更")
    return pictures[key].resource


def image(db, user, pid, learn, key):
    if not re.fullmatch(r"[a-f0-9]{32}", key):
        raise HTTPException(404, "引用配图不存在")
    uid = user.id
    resource = _picture(db, user, pid, learn, key)
    if isinstance(resource, FeaturePrdImage) and not resource.object_key:
        db.refresh(resource, ["data"])
    db.commit()
    data = citation_media.preview(resource)
    # OSS 读取、解码期间权限或图片可能已变化。交付前复核同一引用、文件和账号。
    _picture(db, _reload_actor(db, uid), pid, learn, key)
    return data


def excerpt_media(db, pid, text):
    """Hydrate inline image refs for an already-authorized enterprise passage excerpt."""
    if not pid or not pid.startswith("ek:") or not text or ("![" not in text and "<img" not in text.lower()):
        return None
    parts = pid.split(":")
    if len(parts) != 4 or not parts[1].isdigit() or not parts[2].isdigit():
        return None
    source = db.get(EnterpriseSource, int(parts[1]))
    if not source or source.revision != int(parts[2]):
        return None
    doc, _ = _archive(db, source)
    if not doc:
        return None
    scope = (pid, False, source.lock_version)
    body, pictures = citation_media._archive_images(doc, "", scope, None, excerpt=text)
    if not pictures:
        return None
    return dict(
        text=body,
        local_url=f"/api/enterprise/product-citations/{pid}",
        images=[picture.public(pid, False, key) for key, picture in pictures.items()],
    )
