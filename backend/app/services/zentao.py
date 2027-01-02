"""禅道读取：需求详情、关联研发任务、任务描述与附件。

兼容两种接口（自动选择）：
1. 经典 JSON 接口（PATH_INFO 模式 xxx-view-ID.json，会话登录）：可直接拿到需求关联的任务；
2. RESTful v1 接口（/api.php/v1，Token 登录）：经典接口不可用时回退。
"""
import json
import re
import unicodedata
from copy import copy
from html.parser import HTMLParser
from urllib.parse import parse_qs, urljoin, urlparse

import httpx

from ..config import settings
from ..ai_platform import interrupts
from ..ai_platform.credentials import Credentials
from .uploads import max_upload_bytes
from . import external_docs as ext

_STORY_QUERY = re.compile(r"[?&]storyID=(\d+)(?:&|$)", re.I)
_TASK_PATTERNS = [re.compile(r"task-view-(\d+)", re.I), re.compile(r"[?&]taskID=(\d+)", re.I)]
_EXEC_PATTERN = re.compile(r"execution-storyView-\d+-(\d+)", re.I)
_TASK_TYPES = {"design": "设计", "devel": "开发", "test": "测试", "study": "研究", "discuss": "讨论",
               "ui": "界面", "affair": "事务", "misc": "其他", "request": "需求"}
_TASK_STATUS = {"wait": "未开始", "doing": "进行中", "done": "已完成", "pause": "已暂停",
                "cancel": "已取消", "closed": "已关闭"}


class ZentaoError(Exception):
    pass


class _SiteLoading(ZentaoError):
    """The hosted site is starting. Changing API or credentials will not help."""


def story_command_id(text: str) -> str | None:
    """Recover a short case-writing command from clients that missed the Story marker."""
    text = re.sub(r"[\u200b-\u200f\u2060-\u2064\ufeff]", "", unicodedata.normalize("NFKC", text))
    text = " ".join(text.split())
    command = r"(?:(?:测试)?用例(?:编写|生成)|(?:编写|生成|写)(?:测试)?用例)"
    story = r"禅道\s*(?:研发需求|需求)?\s*(?:编号|号|ID)?\s*:?\s*#?\s*([1-9][0-9]*)"
    sep = r"[\s,:、]*"
    # Full commands only. A reference in a question, a Task or a Bug must stay a question.
    match = re.fullmatch(command + sep + story, text, re.I) or re.fullmatch(story + sep + command, text, re.I)
    return match[1] if match else None


def parse_story_url(raw: str) -> dict:
    """从禅道地址（或纯数字需求ID）解析出 base_url / story_id / execution_id。"""
    raw = (raw or "").strip()
    if re.fullmatch(r"#?[1-9][0-9]*", raw):
        if not settings.ZENTAO_BASE_URL:
            raise ZentaoError("请粘贴完整的禅道需求地址（或在 .env 配置 ZENTAO_BASE_URL 后直接输入需求ID）")
        return {"base_url": settings.ZENTAO_BASE_URL.rstrip("/") + "/", "story_id": int(raw.lstrip("#")),
                "execution_id": None, "url": ""}
    if raw and not Credentials().links([raw])[0]:
        raise ZentaoError("需求链接含配置值，请改用研发需求编号或不含凭据的链接")
    p = urlparse(raw)
    if not p.scheme or not p.netloc:
        raise ZentaoError("禅道地址格式不正确，请粘贴浏览器地址栏中的需求详情链接")
    ref = work_item(raw)
    if not ref or ref[0] != "story" or not int(ref[1]):
        raise ZentaoError("请提供禅道研发需求（Story）编号或详情链接")
    story_id = int(ref[1])
    m = _EXEC_PATTERN.search(raw)
    path = p.path
    if "index.php" in path:
        prefix = path.split("index.php")[0]
    else:
        prefix = path.rsplit("/", 1)[0] + "/"
    return {"base_url": f"{p.scheme}://{p.netloc}{prefix}", "story_id": story_id,
            "execution_id": int(m.group(1)) if m else None, "url": raw}


def work_item(url):
    """Identify detail pages only, without treating links inside a document URL as work items."""
    try:
        page = urlparse(url)
        host = page.hostname
    except ValueError:
        return None
    if page.scheme not in ("https", "http") or not host:
        return None
    if not (host.endswith(".chandao.net") or host == urlparse(settings.ZENTAO_BASE_URL or "").hostname):
        return None
    name = page.path.rsplit("/", 1)[-1]
    if name in ("", "index.php"):
        query = parse_qs(page.query.lower())
        modules = query.get("m", [])
        if "storyid" in query and ("taskid" in query or any(
            module not in ("story", "projectstory", "product", "execution") for module in modules
        )):
            return None
        for kind, pattern in (("story", _STORY_QUERY), ("task", _TASK_PATTERNS[1])):
            if match := pattern.search("?" + page.query):
                return kind, match[1]
    match = re.fullmatch(r"(story|task|projectstory|execution|product)-(view|storyView)-(\d+)(?:-\d+)*(?:\.html)?", name, re.I)
    if match and (match[1].lower() in ("story", "task", "projectstory") or match[2].lower() == "storyview"):
        return ("task" if match[1].lower() == "task" else "story"), match[3]
    return None


DOCUMENT_FIELDS = {"prd_doc": "PRD 文档", "design_doc": "研发设计文档"}
_WORK_ID = re.compile(
    r"(?:(?:禅道)?(?:研发)?(?:需求|任务|story|task)(?:[（(](?:story|task)[)）])?"
    r"\s*(?:id|编号)?\s*[:：=-]?\s*)?#?\s*\d+", re.I)


def _reference_items(value):
    values = value if isinstance(value, (list, tuple)) else [value]
    for entry in values:
        # Keep ASCII semicolons inside URLs (e.g. query strings) intact.
        for part in re.split(r"[；\r\n]", str(entry or "")):
            item = part.strip()
            if item and not all(_WORK_ID.fullmatch(v.strip()) for v in re.split(r"[,，、;]", item)):
                yield item


def split_references(prd_doc="", design_doc=""):
    """Older cases put ZenTao work items into the two document fields."""
    result = {"story_urls": [], "task_urls": []}
    for field, value in (("prd_doc", prd_doc), ("design_doc", design_doc)):
        docs = []
        for part in dict.fromkeys(_reference_items(value)):
            ref = work_item(part) if "://" in part else None
            if ref:
                urls = result[ref[0] + "_urls"]
                if part not in urls:
                    urls.append(part)
            else:
                docs.append(part)
        result[field] = "；".join(docs)
    return result


def clean_document_fields(meta):
    if isinstance(meta, dict) and DOCUMENT_FIELDS.keys() & meta.keys():
        refs = split_references(meta.get("prd_doc"), meta.get("design_doc"))
        for key in DOCUMENT_FIELDS:
            if key in meta:
                meta[key] = refs[key]


def attachment_documents(files, meta=None):
    """Collect actual documents in input order, including sources shared by Story and Task."""
    refs = {key: [(meta or {}).get(key)] for key in DOCUMENT_FIELDS}
    for att in files:
        if att.source_type in ("zentao_story", "zentao_task") or att.kind not in ("prd", "design"):
            continue
        # A Yuque attachment shares the URL of its parent page with sibling files.
        name = att.filename if att.source_type == "yuque_file" else att.source_url or att.filename
        refs[att.kind + "_doc"].append(name)
    clean_document_fields(refs)
    return refs


_LOGIN_ERROR = "禅道登录状态已失效，请重试或检查服务账号"
_PERMISSION_ERROR = "禅道账号无权限查看该对象"


def _check_denial(message: str) -> None:
    # Only classify server text. It may contain credentials, internal URLs or a full login page.
    if re.search(r"user-login|[?&]f=login|登录|sign[ -]?in|log[ -]?in|unauthorized|invalid token", message, re.I):
        raise ZentaoError(_LOGIN_ERROR)
    if re.search(r"权限|拒绝访问|无权|access denied|permission denied|no permission|forbidden", message, re.I):
        raise ZentaoError(_PERMISSION_ERROR)


def _raise_http_error(resp: httpx.Response) -> None:
    if resp.status_code == 401:
        raise ZentaoError(_LOGIN_ERROR)
    if resp.status_code == 403:
        raise ZentaoError(_PERMISSION_ERROR)
    if resp.status_code == 429:
        raise ZentaoError("禅道请求过于频繁，请稍后重试")
    if resp.status_code in (408, 504):
        raise ZentaoError("禅道响应超时，请稍后重试")
    if 300 <= resp.status_code < 400:
        _check_denial(resp.headers.get("location", ""))
        raise ZentaoError("禅道返回重定向，请检查登录状态和禅道地址")
    raise ZentaoError(f"禅道接口返回 HTTP {resp.status_code}，请稍后重试")


def _decode(resp: httpx.Response, *, legacy=False):
    if resp.status_code == 404 or (legacy and resp.status_code in (405, 501)):
        return None
    if resp.status_code != 200:
        _raise_http_error(resp)
    try:
        obj = resp.json()
    except (ValueError, RecursionError):
        _check_denial(resp.text[:4096])
        if legacy:  # Older deployments may only expose a REST endpoint for this object.
            return None
        if not resp.content.strip():
            raise ZentaoError("禅道返回空内容，请稍后重试") from None
        raise ZentaoError("禅道返回的内容不是有效 JSON，请检查接口或登录状态") from None
    if legacy and isinstance(obj, dict) and obj.get("status") == "success" and "data" in obj:
        data = obj["data"]
        try:
            obj = json.loads(data) if isinstance(data, str) else data
        except (ValueError, RecursionError):
            return None
    if not isinstance(obj, dict):
        if legacy:
            return None
        raise ZentaoError("禅道返回的数据格式异常，请稍后重试")
    if not obj.get("id") and obj.get("code") in (401, "401", 403, "403"):
        raise ZentaoError(_LOGIN_ERROR if str(obj["code"]) == "401" else _PERMISSION_ERROR)
    if obj.get("status") in ("fail", "failed", "error") or obj.get("locate") or obj.get("error"):
        for key in ("reason", "message", "error", "locate", "data"):
            if isinstance(obj.get(key), str):
                _check_denial(obj[key])
        if legacy:
            return None
        raise ZentaoError("禅道未能返回所请求的资料，请检查账号和对象状态")
    return obj


_EMAIL = re.compile(r"[\w.+%=-]{1,128}[ \t]*[@＠][ \t]*[a-z0-9.-]{1,253}\.[a-z]{2,}", re.I)
_CREDENTIAL_ROW = re.compile(
    r"^(?P<start>\s*\|?\s*(?P<key>application\s*\(client\)\s*id|directory\s*\(tenant\)\s*id|"
    r"client[ _-]?id|tenant[ _-]?id|secret[ _-]?id|client[ _-]?secret(?:\s*\(value\))?|value)"
    r"\s*(?:\||[:：=])\s*)(?P<value>[^|]+?)(?P<end>\s*(?:\|.*)?)$", re.I
)
_MAIL_START = re.compile(r"^(?:from|发件人)\s*[:：]", re.I)
_MAIL_SUBJECT = re.compile(r"^(?:subject|主题)\s*[:：]", re.I)
_SIGNOFF = re.compile(r"^(?:(?:best|kind|warm)\s+)?(?:regards|thanks(?: and regards)?|sincerely|yours truly)\b", re.I)


def _strip_mail_headers(ocr: str) -> str:
    # Mail screenshots often have many wrapped recipient lines, some with only a name.
    cleaned = []
    for image in re.split(r"(?=^\[正文图片\d+ 识别文字\])", ocr, flags=re.M):
        in_mail = False
        header = []
        for line in image.splitlines():
            if header or _MAIL_START.match(line.strip()):
                if _MAIL_SUBJECT.match(line.strip()):
                    header.clear()
                    in_mail = True
                else:
                    header.append(line)
            elif in_mail and _SIGNOFF.match(line.strip()):
                break
            else:
                cleaned.append(line)
        # A source may legitimately show an unrelated "From:" field without a Subject.
        cleaned.extend(header)
    return "\n".join(cleaned)


def redact_source(text: str, ocr: str = "") -> str:
    """Redact ZenTao evidence before saving to disk, database or model context."""
    return redact_snapshot(text, ocr, {})[0]


def redact_snapshot(text: str, ocr: str, metadata: dict, links=()) -> tuple[str, dict, list[str]]:
    """Share aliases across visible fields, including file titles and task names."""
    if ocr:
        text += "\n\n" + _strip_mail_headers(ocr)
    mask = Credentials()
    result = []
    secret_context = False
    for line in text.splitlines():
        row = _CREDENTIAL_ROW.match(line)
        key = row["key"].lower() if row else ""
        if row and (key != "value" or secret_context):
            value = row["value"].strip()
            if value and not value.startswith("【已脱敏"):
                identifier = key != "value" and key.endswith("id")
                token = mask.alias(value, identifier)
                line = f'{row["start"]}{token}{row["end"]}'
        # A generic 'Value' row acquires meaning only next to a secret field.
        secret_context = bool(re.match(r"^\s*\|?\s*(?:client[ _-]?secret|secret[ _-]?id)\b", line, re.I))
        result.append(line)
    # Mask repeats of a credential in notes, including any OCR copy of the same value.
    text = mask.clean("\n".join(result))
    # Extract links and image references before projecting the visible snapshot.
    fields = mask.clean({k: v for k, v in metadata.items() if k not in ("spec", "verify", "desc")})
    safe_links = mask.links(links)
    for original, safe in zip(links, safe_links):
        if not safe:
            text = text.replace(original, "【链接已隔离】")
    return _EMAIL.sub("【已脱敏邮箱】", mask.echoes(text)), mask.echoes(fields), safe_links


class _InlineImages(HTMLParser):
    """Extract file IDs, never fetch a URL or forward parameters supplied by the document."""

    def __init__(self, base, attachments, limit):
        super().__init__()
        self.base = urlparse(base)
        self.exclude = {int(f["id"]) for f in attachments}
        self.limit = limit
        self.images = {}

    def handle_starttag(self, tag, attrs):
        if tag != "img" or len(self.images) >= self.limit:
            return
        src = dict(attrs).get("src")
        if not src:
            return
        try:
            page = urlparse(urljoin(self.base.geturl(), src))
            if (page.scheme, page.netloc.lower()) != (self.base.scheme, self.base.netloc.lower()):
                return
            name = page.path.rsplit("/", 1)[-1].lower()
            params = None
            if match := re.fullmatch(r"file-read-([1-9][0-9]{0,18})(?:-[a-z0-9_-]+)?(?:\.[a-z0-9]+)?", name):
                file_id = int(match[1])
            elif name in ("pi.php", "index.php", ""):
                query = parse_qs(page.query.lower(), keep_blank_values=True, max_num_fields=32)
                ids = query.get("fileid", [])
                if (query.get("m") != ["file"] or query.get("f") != ["read"] or len(ids) != 1
                        or not re.fullmatch(r"[1-9][0-9]{0,18}", ids[0])):
                    return
                file_id = int(ids[0])
                params = {"m": "file", "f": "read", "fileID": ids[0]}
                ext = query.get("t", [""])[0]
                if ext in ("png", "gif", "jpg", "jpeg", "webp", "bmp"):
                    params["t"] = ext
            else:
                return
        except ValueError:
            # A single malformed URL must not suppress other valid inline images.
            return
        if file_id not in self.exclude and not self.images.get(file_id):
            self.images[file_id] = (name, params) if params else None


class ZentaoClient:
    def __init__(self, base_url: str):
        if not (settings.ZENTAO_ACCOUNT and settings.ZENTAO_PASSWORD):
            raise ZentaoError("尚未配置禅道账号：请在 .env 配置 ZENTAO_ACCOUNT / ZENTAO_PASSWORD（建议只读服务账号）")
        self.base = base_url.rstrip("/") + "/"
        self.client = ext.http_client(follow_redirects=False)
        self.mode = ""          # legacy / rest
        self.session_param: dict = {}
        self.on_loading = None
        self.image_budget = None
        self.missing_images = 0

    def close(self):
        self.client.close()

    def fork_reader(self) -> "ZentaoClient":
        """Reuse authentication only for the same base. Each reader owns its client and must close it."""
        reader = type(self)(self.base)
        try:
            reader.mode = self.mode
            reader.session_param = self.session_param.copy()
            reader.client.timeout = self.client.timeout
            reader.client.headers = self.client.headers.copy()
            for cookie in self.client.cookies.jar:
                reader.client.cookies.jar.set_cookie(copy(cookie))
            return reader
        except Exception:
            reader.close()
            raise

    def __enter__(self):
        try:
            if not self.mode:
                self.login()
        except Exception:
            self.close()
            raise
        return self

    def __exit__(self, *a):
        self.close()

    def _request(self, method, path, **options):
        # Hosted ZenTao can return a loading page with HTTP 200. Real JSON may
        # also be labelled text/html. Match only this known page, never user text.
        for delay in (3, 7, None):
            response = self.client.request(method, self.base + path, **options)
            if (response.status_code != 200 or not response.content.lstrip().startswith(b"<")
                    or "您访问的站点正在加载" not in response.text[:4096]):
                return response
            if delay is None:
                raise _SiteLoading("禅道站点正在加载，请稍后重试")
            (self.on_loading or interrupts.wait)(delay)

    # ---------------- 登录
    def login(self) -> None:
        credentials = {"account": settings.ZENTAO_ACCOUNT, "password": settings.ZENTAO_PASSWORD}
        try:
            sess = _decode(self._request("GET", "api-getSessionID.json"), legacy=True)
            if isinstance(sess, dict) and sess.get("sessionID"):
                name, sid = sess.get("sessionName") or "zentaosid", sess["sessionID"]
                if (not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]+", name)
                        or not isinstance(sid, str) or not re.fullmatch(r"[a-zA-Z0-9_.,-]+", sid)):
                    raise ZentaoError("禅道登录会话格式异常")
                session = {name: sid}
                self.client.cookies.set(name, sid)
                r = self._request("POST", "user-login.json", params=session, data=credentials)
                j = r.json() if r.status_code == 200 else None
                if isinstance(j, dict) and (j.get("status") == "success" or ("status" not in j and j.get("user"))):
                    self.session_param = session
                    self.mode = "legacy"
                    return
        except _SiteLoading:
            raise
        except (httpx.HTTPError, ValueError, RecursionError, ZentaoError):
            pass  # Fall back once. Do not log raw server errors or session-bearing URLs.
        self.client.cookies.clear()
        try:
            r = self._request("POST", "api.php/v1/tokens", json=credentials)
            if r.status_code not in (200, 201):
                _raise_http_error(r)
            data = r.json()
            tok = data.get("token") if isinstance(data, dict) else None
        except httpx.TimeoutException:
            raise ZentaoError("禅道登录超时，请稍后重试") from None
        except httpx.HTTPError:
            raise ZentaoError("无法连接禅道，请检查网络后重试") from None
        except (ValueError, RecursionError):
            raise ZentaoError("禅道登录接口返回格式异常，请检查服务配置") from None
        if not isinstance(tok, str) or not re.fullmatch(r"[!-~]+", tok):
            raise ZentaoError("禅道登录失败：请检查 .env 中的 ZENTAO_ACCOUNT / ZENTAO_PASSWORD")
        self.client.headers["Token"] = tok
        self.mode = "rest"

    # ---------------- 通用
    def _read(self, path: str, params: dict, *, legacy=False):
        try:
            response = self._request("GET", path, params=params or None)
        except httpx.TimeoutException:
            raise ZentaoError("禅道读取超时，请稍后重试") from None
        except httpx.HTTPError:
            raise ZentaoError("无法连接禅道，请检查网络后重试") from None
        return _decode(response, legacy=legacy)

    def _legacy(self, path: str):
        return self._read(path, self.session_param, legacy=True)

    def _rest(self, path: str, **params):
        return self._read("api.php/v1/" + path, params)

    def page_url(self, kind: str, obj_id: int) -> str:
        return f"{self.base}{kind}-view-{obj_id}.html"

    # ---------------- 需求
    def get_story(self, story_id: int, execution_id: int | None = None) -> dict:
        data = self._legacy(f"story-view-{story_id}.json") if self.mode == "legacy" else None
        if isinstance(data, dict) and data.get("story"):
            s = data["story"]
            product = data.get("product") or {}
            module_path = data.get("modulePath") or []
            module = "/".join(m.get("name", "") for m in module_path if isinstance(m, dict)) if isinstance(module_path, list) else ""
            tasks = self._flatten_tasks(s.get("tasks"))
            if not tasks:
                tasks = self._scrape_task_ids(story_id)
            return self._story_out(s, product.get("name") if isinstance(product, dict) else "", module, tasks)
        s = self._rest(f"stories/{story_id}")
        if not s:
            raise ZentaoError(f"没有找到需求 #{story_id}，或账号无权限查看")
        s = s.get("story", s)
        tasks = self._flatten_tasks(s.get("tasks"))
        if not tasks and execution_id:
            tl = self._rest(f"executions/{execution_id}/tasks", limit=1000) or {}
            tasks = [self._task_brief(t) for t in tl.get("tasks", []) if str(t.get("story")) == str(story_id)]
        product = s.get("productName") or (s.get("product") if isinstance(s.get("product"), str) else "")
        return self._story_out(s, product, s.get("moduleName") or "", tasks)

    def _story_out(self, s: dict, product: str, module: str, tasks: list[dict]) -> dict:
        if str(s.get("type") or "").lower() in ("requirement", "epic", "ur", "br"):
            raise ZentaoError("请选择研发需求（Story），用户需求和业务需求不能直接分析")
        sid = int(s.get("id"))
        files = s.get("files") or {}
        files = list(files.values()) if isinstance(files, dict) else files
        return {
            "id": sid, "title": s.get("title", ""), "spec": s.get("spec", "") or "",
            "verify": s.get("verify", "") or "", "status": s.get("status", ""), "stage": s.get("stage", ""),
            "pri": s.get("pri"), "category": s.get("category", ""), "version": s.get("version"),
            "product": product or "", "module": module or "", "keywords": s.get("keywords", "") or "",
            "files": [{"id": int(f.get("id")), "title": f.get("title", ""), "extension": f.get("extension", ""), "size": f.get("size")}
                      for f in files if isinstance(f, dict) and f.get("id")],
            "tasks": tasks, "url": self.page_url("story", sid),
        }

    def _task_brief(self, t: dict) -> dict:
        tid = int(t.get("id"))
        person = t.get("assignedToRealName") or t.get("assignedTo") or ""
        if isinstance(person, dict):
            person = person.get("realname") or person.get("realName") or person.get("account") or ""
        return {"id": tid, "name": t.get("name", ""), "type": _TASK_TYPES.get(t.get("type", ""), t.get("type", "")),
                "status": _TASK_STATUS.get(t.get("status", ""), t.get("status", "")),
                "assignedTo": person if isinstance(person, str) else "",
                "execution": t.get("executionName") or t.get("execution") or "",
                "url": self.page_url("task", tid)}

    def _flatten_tasks(self, raw) -> list[dict]:
        out, seen = [], set()
        groups = raw.values() if isinstance(raw, dict) else [raw or []]
        for g in groups:
            if isinstance(g, dict) and g.get("id"):
                items = [g]
            else:
                items = g.values() if isinstance(g, dict) else g
            for t in items or []:
                if isinstance(t, dict) and t.get("id") and int(t["id"]) not in seen:
                    seen.add(int(t["id"]))
                    out.append(self._task_brief(t))
        return out

    def _scrape_task_ids(self, story_id: int) -> list[dict]:
        try:
            r = self.client.get(self.base + f"story-view-{story_id}.html", params=self.session_param)
            ids = list(dict.fromkeys(int(x) for x in re.findall(r"task-view-(\d+)", r.text)))[:30]
        except httpx.HTTPError:
            return []
        return [self._task_brief({"id": tid, "name": f"任务 #{tid}"}) for tid in ids]

    # ---------------- 任务
    def get_task(self, task_id: int) -> dict:
        if not re.fullmatch(r"[1-9][0-9]{0,18}", str(task_id)):
            raise ZentaoError("禅道任务编号格式异常")
        t = None
        if self.mode == "legacy":
            data = self._legacy(f"task-view-{task_id}.json")
            if isinstance(data, dict):
                t = data.get("task")
        if not t:
            data = self._rest(f"tasks/{task_id}")
            if data is None:
                raise ZentaoError(f"没有找到任务 #{task_id}")
            t = data.get("task", data)
        if (not isinstance(t, dict) or not t.get("id")
                or any(t.get(k) is not None and not isinstance(t[k], str) for k in ("name", "desc", "type", "status"))):
            raise ZentaoError("禅道任务数据格式异常，请稍后重试")
        if str(t["id"]) != str(task_id):
            raise ZentaoError("禅道返回的任务编号与请求不匹配，未纳入分析")
        files = t.get("files") or []
        if not isinstance(files, (list, dict)):
            raise ZentaoError("禅道任务附件格式异常")
        attachments = []
        for f in (files.values() if isinstance(files, dict) else files):
            if (not isinstance(f, dict) or not re.fullmatch(r"[1-9][0-9]{0,18}", str(f.get("id")))
                    or any(f.get(k) is not None and not isinstance(f[k], str) for k in ("title", "extension"))):
                raise ZentaoError("禅道任务附件格式异常")
            attachments.append({"id": int(f["id"]), "title": f.get("title") or "",
                                "extension": f.get("extension") or "", "size": f.get("size")})
        return dict(t, files=attachments)

    # ---------------- 附件 / 正文图片
    def download_file(self, file_id: int, *, max_bytes: int | None = None) -> bytes | None:
        for path in (f"file-download-{file_id}-click.html", f"file-read-{file_id}.html"):
            data = self._download(path, self.session_param, max_bytes)
            if data:
                return data
        return None

    def _download(self, path: str, params: dict, max_bytes: int | None = None) -> bytes | None:
        try:
            options = {}
            if self.image_budget:
                left = self.image_budget()
                if left <= 0:
                    return None
                options["timeout"] = min(left, self.client.timeout.read or left)
            with self.client.stream("GET", self.base + path, params=params, **options) as r:
                ctype = r.headers.get("content-type", "").lower()
                if r.status_code != 200 or "text/html" in ctype or "json" in ctype:
                    return None
                limit = max_upload_bytes() if max_bytes is None else max_bytes
                data = bytearray()
                for chunk in r.iter_bytes(65536):
                    if self.image_budget and self.image_budget() <= 0:
                        return None
                    if len(data) + len(chunk) > limit:
                        raise ZentaoError("附件超过大小上限，已停止下载")
                    data.extend(chunk)
                return bytes(data) or None
        except httpx.HTTPError:
            return None

    def ocr_inline_images(self, html: str, limit: int | None = None, *, attachments=()) -> str:
        images = _InlineImages(self.base, attachments, settings.EXTERNAL_MAX_IMAGES if limit is None else limit)
        images.feed(html or "")
        images.close()
        parts = []
        for i, (fid, fallback) in enumerate(images.images.items(), 1):
            if self.image_budget and self.image_budget() <= 0:
                self.missing_images += len(images.images) - i + 1
                break
            data = self.download_file(fid)
            if not data and fallback:
                path, params = fallback
                data = self._download(path, {**params, **self.session_param})
            if not data:
                self.missing_images += 1
            else:
                words = ext.ocr_image_bytes(data).strip()
                if words:
                    parts.append(f"[正文图片{i} 识别文字]\n{words[:2500]}")
        return "\n\n".join(parts)


def parse_task_ids(raw: str) -> list[int]:
    ids = []
    for pat in _TASK_PATTERNS:
        ids += [int(x) for x in pat.findall(raw or "")]
    return ids

