"""外部文档读取：语雀 / 飞书 / Figma，以及 HTML 转文本、链接识别、远程图片 OCR、来源入库。

所有读取结果统一保存为 Attachment（带 source_type / source_url），复用现有「附件 → Agent 上下文」链路。
"""
import html as html_lib
import logging
import re
import tempfile
import uuid
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlparse

import httpx
from sqlalchemy.orm import Session

from ..config import settings
from ..domain.errors import SourceError
from ..models import Attachment
from . import doc_parser, figma, object_storage
from .figma import canonical_figma_url as canonical_figma_url

log = logging.getLogger(__name__)

# 测试时可替换为 httpx.MockTransport
_transport: httpx.BaseTransport | None = None
_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) KasiQA/1.0"


def http_client(**kw) -> httpx.Client:
    headers = {"User-Agent": _UA, **kw.pop("headers", {})}
    return httpx.Client(transport=_transport, timeout=settings.EXTERNAL_TIMEOUT,
                        follow_redirects=kw.pop("follow_redirects", True), headers=headers, **kw)


# ---------------------------------------------------------------- 文本工具
_URL_RE = re.compile(r"https?://[^\s\"'<>，。；、）)\]]+", re.I)


def html_to_text(html: str) -> str:
    if not html:
        return ""
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", html)
    s = re.sub(r"(?is)<img[^>]*?src=[\"']([^\"']+)[\"'][^>]*>", r" [图片:\1] ", s)
    s = re.sub(r"(?is)<a[^>]*?href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>",
               lambda m: m.group(2) if m.group(1) in m.group(2) else f"{m.group(2)}（{m.group(1)}）", s)
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)
    s = re.sub(r"(?i)</(p|div|li|tr|h[1-6]|section|blockquote)>", "\n", s)
    s = re.sub(r"(?i)<li[^>]*>", "• ", s)
    s = re.sub(r"(?i)</t[dh]>", " | ", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = html_lib.unescape(s).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in s.splitlines()]
    out, blank = [], 0
    for ln in lines:
        if ln:
            out.append(ln)
            blank = 0
        elif blank == 0 and out:
            out.append("")
            blank = 1
    return "\n".join(out).strip()


def extract_links(*texts: str) -> list[str]:
    seen, out = set(), []
    for t in texts:
        for u in _URL_RE.findall(html_lib.unescape(t or "")):
            u = u.rstrip(".,;:!?）)")
            if u not in seen:
                seen.add(u)
                out.append(u)
    return out


def classify_link(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if host == "yuque.com" or host.endswith(".yuque.com"):
        return "yuque"
    if any(host == root or host.endswith("." + root)
           for root in ("feishu.cn", "larksuite.com", "feishu.net", "larkoffice.com")):
        return "feishu"
    if host == "figma.com" or host.endswith(".figma.com"):
        return "figma"
    return "other"


SOURCE_LABELS = {
    "zentao_bug": "禅道 Bug",
    "zentao_story": "禅道需求", "zentao_task": "禅道研发任务", "zentao_file": "禅道附件",
    "yuque": "语雀文档", "yuque_file": "语雀附件", "feishu": "飞书文档", "figma": "Figma 设计稿", "upload": "上传文件", "other": "外部链接",
}


def integration_status() -> dict:
    return {
        "zentao": bool(settings.ZENTAO_ACCOUNT and settings.ZENTAO_PASSWORD),
        "yuque": bool(settings.YUQUE_TOKEN),
        "feishu": bool(settings.FEISHU_APP_ID and settings.FEISHU_APP_SECRET),
        "figma": bool(settings.FIGMA_TOKEN),
    }


# ---------------------------------------------------------------- 图片 OCR
_MD_IMG_RE = re.compile(r"!\[[^\]]*\]\((https?://[^)\s]+)\)")
_TAG_IMG_RE = re.compile(r"\[图片:(https?://[^\]\s]+)\]")


def ocr_image_bytes(data: bytes, suffix: str = ".png") -> str:
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=True) as f:
        f.write(data)
        f.flush()
        try:
            return doc_parser.ocr_image(f.name)
        except Exception as e:  # noqa: BLE001
            log.info("ocr failed: %s", e)
            return ""


def ocr_remote_images(text: str, client: httpx.Client | None = None, limit: int | None = None) -> str:
    """识别 Markdown/HTML 正文中的图片文字（原型图、流程图截图），追加到正文末尾。"""
    urls = list(dict.fromkeys(_MD_IMG_RE.findall(text) + _TAG_IMG_RE.findall(text)))
    urls = urls[: (settings.EXTERNAL_MAX_IMAGES if limit is None else limit)]
    if not urls:
        return text
    own = client is None
    client = client or http_client()
    parts = []
    try:
        for i, u in enumerate(urls, 1):
            try:
                r = client.get(u)
                if r.status_code != 200 or not r.headers.get("content-type", "").startswith("image/"):
                    continue
                words = ocr_image_bytes(r.content, Path(urlparse(u).path).suffix or ".png").strip()
                if words:
                    parts.append(f"[文档图片{i} 识别文字]\n{words[:2500]}")
            except Exception as e:  # noqa: BLE001
                log.info("image fetch failed %s: %s", u, e)
    finally:
        if own:
            client.close()
    return text + ("\n\n" + "\n\n".join(parts) if parts else "")


# ---------------------------------------------------------------- 语雀
def fetch_yuque(url: str, user: str = "") -> dict:
    from . import yuque_browser, yuque_agent

    p = urlparse(url)
    parts = [x for x in p.path.split("/") if x]
    if len(parts) != 3 or not all(re.fullmatch(r"[a-zA-Z0-9_-]+", seg) for seg in parts):
        raise SourceError("语雀地址格式不正确（应为 https://www.yuque.com/团队/知识库/文档）")
    ns, slug = f"{parts[0]}/{parts[1]}", parts[2]
    if p.scheme != "https" or classify_link(url) != "yuque" or p.username or p.port not in (None, 443):
        raise SourceError("请使用语雀 HTTPS 文档链接")
    if (user and p.hostname in ("www.yuque.com", "yuque.com")
            and (yuque_agent.connected(user) or yuque_agent.is_requested())):
        return yuque_agent.read(user, url)
    if not settings.YUQUE_TOKEN and user and yuque_browser.enabled(user):
        return yuque_browser.read(user, url)
    base = f"https://{p.hostname}"
    with http_client() as c:
        if settings.YUQUE_TOKEN:
            r = c.get(f"{base}/api/v2/repos/{ns}/docs/{slug}", params={"raw": 1},
                      headers={"X-Auth-Token": settings.YUQUE_TOKEN}, follow_redirects=False)
            if r.status_code == 200:
                d = r.json().get("data") or {}
                body = d.get("body") or html_to_text(d.get("body_html") or "")
                if body.strip():
                    return {"title": d.get("title") or slug, "text": ocr_remote_images(body, c)}
            elif r.status_code in (401, 403):
                raise SourceError("语雀 Token 无权访问该文档（请确认 Token 所属账号有该知识库的阅读权限）")
            elif r.status_code == 404:
                raise SourceError("语雀文档不存在或无权限")
        # 未配置 Token：尝试公开文档的 Markdown 导出
        r = c.get(f"{base}/{ns}/{slug}/markdown",
                  params={"attachment": "false", "latexcode": "false", "anchor": "false", "linebreak": "false"})
        ctype = r.headers.get("content-type", "")
        if r.status_code == 200 and "html" not in ctype and r.text.strip():
            body = r.text
            m = re.search(r"^#\s+(.+)$", body, re.M)
            return {"title": m.group(1).strip() if m else slug, "text": ocr_remote_images(body, c)}
    raise SourceError("语雀助手未连接或无阅读权限，请检查本机 Chrome 和工作台登录状态")


# ---------------------------------------------------------------- 飞书
def _feishu_api_base(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return "https://open.larksuite.com" if host.endswith("larksuite.com") else "https://open.feishu.cn"


def fetch_feishu(url: str) -> dict:
    if not (settings.FEISHU_APP_ID and settings.FEISHU_APP_SECRET):
        raise SourceError("飞书文档需要授权：请在 .env 配置 FEISHU_APP_ID / FEISHU_APP_SECRET")
    p = urlparse(url)
    m = re.search(r"/(docx|docs|doc|wiki)/([A-Za-z0-9]+)", p.path)
    if not m:
        raise SourceError("暂只支持飞书云文档（docx / docs / wiki）链接")
    typ, token = m.group(1), m.group(2)
    if p.scheme != "https" or classify_link(url) != "feishu" or p.username:
        raise SourceError("请使用飞书 HTTPS 文档链接")
    api = _feishu_api_base(url)

    def ok(resp: httpx.Response) -> dict:
        try:
            j = resp.json()
        except ValueError:
            raise SourceError(f"飞书接口返回异常（HTTP {resp.status_code}）") from None
        if j.get("code") not in (0, None):
            msg = j.get("msg") or ""
            if j.get("code") in (99991672, 99991663, 1770032, 91403, 1254302) or "permission" in msg.lower():
                raise SourceError("飞书应用无权限读取该文档：请在文档右上角「…→ 添加文档应用」中添加本应用")
            raise SourceError(f"飞书接口错误：{msg or j.get('code')}")
        return j.get("data") or j

    with http_client() as c:
        tok = ok(c.post(f"{api}/open-apis/auth/v3/tenant_access_token/internal", follow_redirects=False,
                        json={"app_id": settings.FEISHU_APP_ID, "app_secret": settings.FEISHU_APP_SECRET}))
        access = tok.get("tenant_access_token")
        if not access:
            raise SourceError("飞书应用凭证无效（App ID / Secret 不正确）")
        h = {"Authorization": f"Bearer {access}"}
        title = ""
        if typ == "wiki":
            node = ok(c.get(f"{api}/open-apis/wiki/v2/spaces/get_node", params={"token": token}, headers=h)).get("node") or {}
            typ, token, title = node.get("obj_type") or "docx", node.get("obj_token") or token, node.get("title") or ""
        if typ == "docx":
            content = ok(c.get(f"{api}/open-apis/docx/v1/documents/{token}/raw_content", headers=h)).get("content", "")
            if not title:
                try:
                    title = ok(c.get(f"{api}/open-apis/docx/v1/documents/{token}", headers=h)) \
                        .get("document", {}).get("title", "")
                except SourceError:
                    title = ""
        elif typ in ("doc", "docs"):
            content = ok(c.get(f"{api}/open-apis/doc/v2/{token}/raw_content", headers=h)).get("content", "")
        else:
            raise SourceError(f"暂不支持读取飞书 {typ} 类型（仅支持文档）")
    if not content.strip():
        raise SourceError("飞书文档内容为空")
    return {"title": title or "飞书文档", "text": content}


# ---------------------------------------------------------------- Figma
def fetch_figma(url: str) -> dict:
    with http_client(follow_redirects=False) as client:
        return figma.fetch(client, url, settings.FIGMA_TOKEN)


FETCHERS = {"yuque": fetch_yuque, "feishu": fetch_feishu, "figma": fetch_figma}


# ---------------------------------------------------------------- 来源入库
def save_source(db: Session, user: str, *, source_type: str, title: str, url: str, kind: str,
                text: str, data: bytes | None = None, filename: str | None = None, mime: str = "") -> Attachment:
    folder = Path(settings.DATA_DIR) / "attachments" / datetime.now().strftime("%Y%m")
    caption = f"{SOURCE_LABELS.get(source_type, '来源')}（{len(text)} 字）"
    if data is not None:
        suffix = Path(filename or "").suffix[:16] or ".bin"
    else:
        suffix = ".md"
        data = f"# {title}\n\n来源：{url}\n\n{text}".encode()
        mime = mime or "text/markdown"
        # Keep the snapshot for bounded recovery. Uploaded binaries already have
        # parser limits and a second cut could drop their truncation notice.
        if source_type != "yuque" and len(text) > doc_parser.MAX_TEXT:
            caption += " · 正文已截断 · 原件版本 " + sha256(data).hexdigest()
            text = text[:doc_parser.MAX_TEXT]
    # Keep a stable per-file identity for cloned attachments and search grouping.
    path = folder / f"{uuid.uuid4().hex}{suffix}"
    if settings.OBJECT_STORAGE_BACKEND == "database":
        folder.mkdir(parents=True, exist_ok=True)
        object_storage.write_snapshot(db, path, data)
    att = Attachment(kind=kind, filename=(filename or title)[:250], stored_path=str(path), mime=mime or "",
                     size=len(data), caption=caption, extracted_text=text, uploaded_by=user,
                     source_type=source_type, source_url=url[:1000])
    object_storage.store_attachment(db, att, data)
    db.add(att)
    db.flush()
    return att


def source_brief(att: Attachment | None, *, source_type: str, title: str, url: str,
                 status: str = "ok", message: str = "", parent: str = "") -> dict:
    return {
        "attachment_id": att.id if att else None,
        "source_type": source_type, "type_label": SOURCE_LABELS.get(source_type, "来源"),
        "kind": att.kind if att else "", "title": title, "url": url,
        "chars": len(att.extracted_text or "") if att else 0,
        "status": status, "message": message, "parent": parent,
    }


def fetch_link(db: Session, user: str, url: str, kind: str, parent: str = "") -> list[dict]:
    """读取一个外部链接并入库，返回来源描述（成功或失败原因）。"""
    return save_link(db, user, prepare_link(user, url, parent), kind, parent)


def prepare_link(user: str, url: str, parent: str):
    """Perform remote reads without holding a job transaction or writing attachments."""
    typ = classify_link(url)
    fetcher = FETCHERS.get(typ)
    if not fetcher:
        return []
    try:
        if typ == "figma":
            try:
                url = canonical_figma_url(url)
            except SourceError as exc:
                return [source_brief(None, source_type=typ, title="Figma 设计稿", url="", status="failed",
                                     message=str(exc), parent=parent)]
        res = fetch_yuque(url, user) if typ == "yuque" else fetcher(url)
    except SourceError as e:
        return [source_brief(None, source_type=typ, title=url, url=url, status="failed", message=str(e), parent=parent)]
    except httpx.HTTPError as e:
        return [source_brief(None, source_type=typ, title=url, url=url, status="failed",
                             message=f"网络请求失败：{e.__class__.__name__}", parent=parent)]
    except Exception as e:  # noqa: BLE001
        if typ == "figma":
            return [source_brief(None, source_type=typ, title=url, url=url, status="failed",
                                 message="Figma 读取失败，请稍后重试", parent=parent)]
        log.warning("fetch %s failed: %s", typ, type(e).__name__)
        return [source_brief(None, source_type=typ, title=url, url=url, status="failed", message="文档读取失败，请稍后重试", parent=parent)]
    if res.get("image"):
        res = dict(res, image_text=ocr_image_bytes(res["image"]))
    return typ, url, res


def save_link(db: Session, user: str, prepared, kind: str, parent: str) -> list[dict]:
    if isinstance(prepared, list):  # Explicitly skipped or failed links have no attachment.
        return [dict(row, parent=parent) for row in prepared]
    typ, url, res = prepared
    out = []
    if typ == "figma":
        from . import design_graph
        res = dict(res, text=f"Figma 版本 {res['version']} · {res['fetched_at']}\n{res['text']}")
    att = save_source(db, user, source_type=typ, title=res["title"], url=url,
                      kind="design" if typ == "figma" else kind, text=res["text"]) if res["text"] or not res.get("files") else None
    out.append(source_brief(att, source_type=typ, title=res["title"], url=url, parent=parent))
    if typ == "figma" and att and res.get("graph"):
        design_graph.store_attachment(db, att.id, None, res)
    if res.get("files"):
        out[-1]["files"] = res["files"]
    if typ == "yuque" and res.get("scan"):
        out[-1]["scan"] = res["scan"]
    elif typ == "yuque":
        out[-1]["method"] = "external"
    if res.get("image"):
        words = res["image_text"]
        img = save_source(db, user, source_type="figma", title=f"{res['title']}（画板截图）", url=url,
                          kind="image", text=words, data=res["image"],
                          filename=f"{res['title'][:60]}_画板.png", mime="image/png")
        img.caption = words[:300] or "Figma 画板截图"
        out.append(source_brief(img, source_type="figma", title=img.filename, url=url, parent=parent))
    if typ == "figma":
        for row in out:
            row.update({k: res[k] for k in ("file_key", "node_id", "version", "fetched_at")})
        out[0].update(message=res["warning"], snapshot_missing=bool(res["node_id"] and not res["image"]))
    return out
