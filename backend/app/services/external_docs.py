"""外部文档读取：语雀 / 飞书 / Figma，以及 HTML 转文本、链接识别、远程图片 OCR、来源入库。

所有读取结果统一保存为 Attachment（带 source_type / source_url），复用现有「附件 → Agent 上下文」链路。
"""
import html as html_lib
import logging
import re
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Attachment
from . import doc_parser

log = logging.getLogger(__name__)

# 测试时可替换为 httpx.MockTransport
_transport: httpx.BaseTransport | None = None
_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) KasiQA/1.0"


def http_client(**kw) -> httpx.Client:
    headers = {"User-Agent": _UA, **kw.pop("headers", {})}
    return httpx.Client(transport=_transport, timeout=settings.EXTERNAL_TIMEOUT,
                        follow_redirects=kw.pop("follow_redirects", True), headers=headers, **kw)


class SourceError(Exception):
    """读取失败（未授权、无权限、地址无效等），message 直接展示给测试人员。"""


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
            and (yuque_agent.connected(user) or yuque_agent._requested.get())):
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
def _walk_figma(node: dict, depth: int, out: list[str], budget: list[int]) -> None:
    if budget[0] <= 0 or not isinstance(node, dict):
        return
    t = node.get("type")
    name = (node.get("name") or "").strip()
    if t in ("CANVAS", "FRAME", "SECTION", "COMPONENT_SET") and depth <= 3 and name:
        line = f"{'#' * min(depth + 2, 5)} {name}"
        out.append(line)
        budget[0] -= len(line)
    elif t == "TEXT":
        chars = (node.get("characters") or "").strip()
        if chars:
            line = re.sub(r"\s+", " ", chars)[:300]
            out.append(f"- {line}")
            budget[0] -= len(line)
    for ch in node.get("children") or []:
        _walk_figma(ch, depth + 1, out, budget)


def fetch_figma(url: str) -> dict:
    if not settings.FIGMA_TOKEN:
        raise SourceError("Figma 设计稿需要授权：请在 .env 配置 FIGMA_TOKEN")
    p = urlparse(url)
    m = re.search(r"/(?:file|design|proto|board)/([A-Za-z0-9]+)", p.path)
    if not m:
        raise SourceError("Figma 地址格式不正确")
    key = m.group(1)
    node_id = (parse_qs(p.query).get("node-id") or [""])[0].replace("-", ":")
    h = {"X-Figma-Token": settings.FIGMA_TOKEN}
    image_bytes = b""
    with http_client() as c:
        if node_id:
            r = c.get(f"https://api.figma.com/v1/files/{key}/nodes", params={"ids": node_id}, headers=h)
        else:
            r = c.get(f"https://api.figma.com/v1/files/{key}", params={"depth": 4}, headers=h)
        if r.status_code in (401, 403):
            raise SourceError("Figma Token 无权访问该文件（请确认 Token 所属账号能打开此设计稿）")
        if r.status_code == 404:
            raise SourceError("Figma 文件不存在或无权限")
        r.raise_for_status()
        j = r.json()
        title = j.get("name") or "Figma 设计稿"
        roots = [v.get("document") for v in (j.get("nodes") or {}).values()] if node_id else [j.get("document")]
        lines: list[str] = []
        for root in roots:
            _walk_figma(root or {}, 0, lines, [30000])
        if node_id:  # 指定画板时渲染一张 PNG，作为 UI 图供 OCR / 视觉模型参考
            try:
                ir = c.get(f"https://api.figma.com/v1/images/{key}",
                           params={"ids": node_id, "format": "png", "scale": 1}, headers=h)
                img_url = (ir.json().get("images") or {}).get(node_id)
                if img_url:
                    image_bytes = c.get(img_url).content
            except Exception as e:  # noqa: BLE001
                log.info("figma render failed: %s", e)
    text = "\n".join(lines).strip()
    if not text:
        raise SourceError("Figma 设计稿中没有读取到文字图层")
    return {"title": title, "text": text, "image": image_bytes}


FETCHERS = {"yuque": fetch_yuque, "feishu": fetch_feishu, "figma": fetch_figma}


# ---------------------------------------------------------------- 来源入库
def save_source(db: Session, user: str, *, source_type: str, title: str, url: str, kind: str,
                text: str, data: bytes | None = None, filename: str | None = None, mime: str = "") -> Attachment:
    folder = Path(settings.DATA_DIR) / "attachments" / datetime.now().strftime("%Y%m")
    folder.mkdir(parents=True, exist_ok=True)
    if data is not None:
        suffix = Path(filename or "").suffix[:16] or ".bin"
        path = folder / f"{uuid.uuid4().hex}{suffix}"
        path.write_bytes(data)
        size = len(data)
    else:
        path = folder / f"{uuid.uuid4().hex}.md"
        path.write_text(f"# {title}\n\n来源：{url}\n\n{text}", encoding="utf-8")
        size = path.stat().st_size
        mime = mime or "text/markdown"
    att = Attachment(kind=kind, filename=(filename or title)[:250], stored_path=str(path), mime=mime or "",
                     size=size, caption=f"{SOURCE_LABELS.get(source_type, '来源')}（{len(text)} 字）",
                     extracted_text=text if source_type == "yuque" else text[:60000], uploaded_by=user,
                     source_type=source_type, source_url=url[:1000])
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
    typ = classify_link(url)
    fetcher = FETCHERS.get(typ)
    if not fetcher:
        return []
    try:
        res = fetch_yuque(url, user) if typ == "yuque" else fetcher(url)
    except SourceError as e:
        return [source_brief(None, source_type=typ, title=url, url=url, status="failed", message=str(e), parent=parent)]
    except httpx.HTTPError as e:
        return [source_brief(None, source_type=typ, title=url, url=url, status="failed",
                             message=f"网络请求失败：{e.__class__.__name__}", parent=parent)]
    except Exception as e:  # noqa: BLE001
        log.exception("fetch %s failed", url)
        return [source_brief(None, source_type=typ, title=url, url=url, status="failed", message=str(e), parent=parent)]
    out = []
    att = save_source(db, user, source_type=typ, title=res["title"], url=url,
                      kind="design" if typ == "figma" else kind, text=res["text"]) if res["text"] or not res.get("files") else None
    out.append(source_brief(att, source_type=typ, title=res["title"], url=url, parent=parent))
    if res.get("files"):
        out[-1]["files"] = res["files"]
    if typ == "yuque" and res.get("scan"):
        out[-1]["scan"] = res["scan"]
    elif typ == "yuque":
        out[-1]["method"] = "external"
    if res.get("image"):
        words = ocr_image_bytes(res["image"])
        img = save_source(db, user, source_type="figma", title=f"{res['title']}（画板截图）", url=url,
                          kind="image", text=words, data=res["image"],
                          filename=f"{res['title'][:60]}_画板.png", mime="image/png")
        img.caption = words[:300] or "Figma 画板截图"
        out.append(source_brief(img, source_type="figma", title=img.filename, url=url, parent=parent))
    return out
