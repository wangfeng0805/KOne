"""禅道读取：需求详情、关联研发任务、任务描述与附件。

兼容两种接口（自动选择）：
1. 经典 JSON 接口（PATH_INFO 模式 xxx-view-ID.json，会话登录）：可直接拿到需求关联的任务；
2. RESTful v1 接口（/api.php/v1，Token 登录）：经典接口不可用时回退。
"""
import json
import logging
import re
from urllib.parse import urlparse

import httpx

from ..config import settings
from . import external_docs as ext

log = logging.getLogger(__name__)

_STORY_PATTERNS = [
    re.compile(r"(?:story|projectstory|execution|product|requirement|epic)-(?:view|storyView)-(\d+)", re.I),
    re.compile(r"[?&]storyID=(\d+)", re.I),
]
_TASK_PATTERNS = [re.compile(r"task-view-(\d+)", re.I), re.compile(r"[?&]taskID=(\d+)", re.I)]
_EXEC_PATTERN = re.compile(r"execution-storyView-\d+-(\d+)", re.I)
_TASK_TYPES = {"design": "设计", "devel": "开发", "test": "测试", "study": "研究", "discuss": "讨论",
               "ui": "界面", "affair": "事务", "misc": "其他", "request": "需求"}
_TASK_STATUS = {"wait": "未开始", "doing": "进行中", "done": "已完成", "pause": "已暂停",
                "cancel": "已取消", "closed": "已关闭"}


class ZentaoError(Exception):
    pass


def parse_story_url(raw: str) -> dict:
    """从禅道地址（或纯数字需求ID）解析出 base_url / story_id / execution_id。"""
    raw = (raw or "").strip()
    if raw.lstrip("#").isdigit():
        if not settings.ZENTAO_BASE_URL:
            raise ZentaoError("请粘贴完整的禅道需求地址（或在 .env 配置 ZENTAO_BASE_URL 后直接输入需求ID）")
        return {"base_url": settings.ZENTAO_BASE_URL.rstrip("/") + "/", "story_id": int(raw.lstrip("#")),
                "execution_id": None, "url": ""}
    p = urlparse(raw)
    if not p.scheme or not p.netloc:
        raise ZentaoError("禅道地址格式不正确，请粘贴浏览器地址栏中的需求详情链接")
    story_id = None
    for pat in _STORY_PATTERNS:
        m = pat.search(raw)
        if m:
            story_id = int(m.group(1))
            break
    if not story_id:
        raise ZentaoError("没有在地址中识别到需求编号，请打开需求详情页后复制地址")
    m = _EXEC_PATTERN.search(raw)
    path = p.path
    if "index.php" in path:
        prefix = path.split("index.php")[0]
    else:
        prefix = path.rsplit("/", 1)[0] + "/"
    return {"base_url": f"{p.scheme}://{p.netloc}{prefix}", "story_id": story_id,
            "execution_id": int(m.group(1)) if m else None, "url": raw}


def _decode(resp: httpx.Response):
    try:
        j = resp.json()
    except ValueError:
        return None
    if isinstance(j, dict) and "data" in j and isinstance(j["data"], str) and j.get("status"):
        if j.get("status") != "success":
            return None
        try:
            return json.loads(j["data"])
        except ValueError:
            return None
    return j


class ZentaoClient:
    def __init__(self, base_url: str):
        if not (settings.ZENTAO_ACCOUNT and settings.ZENTAO_PASSWORD):
            raise ZentaoError("尚未配置禅道账号：请在 .env 配置 ZENTAO_ACCOUNT / ZENTAO_PASSWORD（建议只读服务账号）")
        self.base = base_url.rstrip("/") + "/"
        self.client = ext.http_client(follow_redirects=False)
        self.mode = ""          # legacy / rest
        self.session_param: dict = {}

    def close(self):
        self.client.close()

    def __enter__(self):
        try:
            self.login()
        except Exception:
            self.close()
            raise
        return self

    def __exit__(self, *a):
        self.close()

    # ---------------- 登录
    def login(self) -> None:
        try:
            sess = _decode(self.client.get(self.base + "api-getSessionID.json"))
            if isinstance(sess, dict) and sess.get("sessionID"):
                name, sid = sess.get("sessionName") or "zentaosid", sess["sessionID"]
                self.session_param = {name: sid}
                self.client.cookies.set(name, sid)
                r = self.client.post(self.base + "user-login.json", params=self.session_param,
                                     data={"account": settings.ZENTAO_ACCOUNT, "password": settings.ZENTAO_PASSWORD})
                j = r.json() if r.headers.get("content-type", "").find("json") >= 0 else {}
                if j.get("status") == "success" or j.get("user"):
                    self.mode = "legacy"
                    return
                if j.get("status") == "failed" and "reason" in j:
                    log.info("zentao legacy login failed: %s", j.get("reason"))
        except (httpx.HTTPError, ValueError) as e:
            log.info("zentao legacy login unavailable: %s", e)
        try:
            r = self.client.post(self.base + "api.php/v1/tokens",
                                 json={"account": settings.ZENTAO_ACCOUNT, "password": settings.ZENTAO_PASSWORD})
            tok = (r.json() or {}).get("token") if r.status_code in (200, 201) else None
        except (httpx.HTTPError, ValueError) as e:
            raise ZentaoError(f"无法连接禅道：{e.__class__.__name__}") from e
        if not tok:
            raise ZentaoError("禅道登录失败：请检查 .env 中的 ZENTAO_ACCOUNT / ZENTAO_PASSWORD")
        self.client.headers["Token"] = tok
        self.mode = "rest"

    # ---------------- 通用
    def _legacy(self, path: str):
        r = self.client.get(self.base + path, params=self.session_param)
        if r.status_code != 200:
            return None
        return _decode(r)

    def _rest(self, path: str, **params):
        r = self.client.get(self.base + "api.php/v1/" + path, params=params or None)
        if r.status_code == 404:
            return None
        if r.status_code in (401, 403):
            raise ZentaoError("禅道账号无权限查看该对象")
        return r.json() if r.status_code == 200 else None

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
        sid = int(s.get("id"))
        files = s.get("files") or {}
        files = list(files.values()) if isinstance(files, dict) else files
        return {
            "id": sid, "title": s.get("title", ""), "spec": s.get("spec", "") or "",
            "verify": s.get("verify", "") or "", "status": s.get("status", ""), "stage": s.get("stage", ""),
            "pri": s.get("pri"), "category": s.get("category", ""), "version": s.get("version"),
            "product": product or "", "module": module or "", "keywords": s.get("keywords", "") or "",
            "files": [{"id": int(f.get("id")), "title": f.get("title", ""), "extension": f.get("extension", "")}
                      for f in files if isinstance(f, dict) and f.get("id")],
            "tasks": tasks, "url": self.page_url("story", sid),
        }

    def _task_brief(self, t: dict) -> dict:
        tid = int(t.get("id"))
        return {"id": tid, "name": t.get("name", ""), "type": _TASK_TYPES.get(t.get("type", ""), t.get("type", "")),
                "status": _TASK_STATUS.get(t.get("status", ""), t.get("status", "")),
                "assignedTo": t.get("assignedToRealName") or t.get("assignedTo") or "",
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
        t = None
        if self.mode == "legacy":
            data = self._legacy(f"task-view-{task_id}.json")
            if isinstance(data, dict):
                t = data.get("task")
        if not t:
            t = self._rest(f"tasks/{task_id}")
            t = (t or {}).get("task", t)
        if not t:
            raise ZentaoError(f"没有找到任务 #{task_id}")
        files = t.get("files") or {}
        t["files"] = [{"id": int(f.get("id")), "title": f.get("title", ""), "extension": f.get("extension", "")}
                      for f in (files.values() if isinstance(files, dict) else files)
                      if isinstance(f, dict) and f.get("id")]
        return t

    # ---------------- 附件 / 正文图片
    def download_file(self, file_id: int) -> bytes | None:
        for path in (f"file-download-{file_id}-click.html", f"file-read-{file_id}.html"):
            try:
                r = self.client.get(self.base + path, params=self.session_param)
            except httpx.HTTPError:
                continue
            ctype = r.headers.get("content-type", "")
            if r.status_code == 200 and r.content and "text/html" not in ctype and "json" not in ctype:
                return r.content
        return None

    def ocr_inline_images(self, html: str, limit: int | None = None) -> str:
        ids = list(dict.fromkeys(re.findall(r"file-read-(\d+)", html or "")))
        ids = ids[: (settings.EXTERNAL_MAX_IMAGES if limit is None else limit)]
        parts = []
        for i, fid in enumerate(ids, 1):
            data = self.download_file(int(fid))
            if data:
                words = ext.ocr_image_bytes(data).strip()
                if words:
                    parts.append(f"[正文图片{i} 识别文字]\n{words[:2500]}")
        return "\n\n".join(parts)


def parse_task_ids(raw: str) -> list[int]:
    ids = []
    for pat in _TASK_PATTERNS:
        ids += [int(x) for x in pat.findall(raw or "")]
    return ids

