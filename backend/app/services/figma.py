"""Read a versioned, bounded design snapshot. Never send credentials to an asset host."""
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
import re
from urllib.parse import parse_qs, urlsplit

from fastapi import HTTPException, UploadFile
import httpx

from ..domain.errors import SourceError
from .uploads import read_screenshot

_MAX_JSON = 24 * 1024**2
_MAX_PNG_MB = 5
_MAX_FRAMES = 200
_NODE = re.compile(r"[0-9]{1,20}:[0-9]{1,20}")


def parse_link(url: str) -> tuple[str, str]:
    invalid = "请提供有效的 Figma HTTPS 设计稿、原型或文件链接"
    try:
        p = urlsplit(url.strip())
        query = parse_qs(p.query, keep_blank_values=True, max_num_fields=64)
    except ValueError:
        raise SourceError(invalid) from None
    match = re.match(r"^/(?:file|design|proto|board)/([A-Za-z0-9_-]{1,128})(?:/|$)", p.path)
    if (not match or p.scheme != "https" or p.netloc.lower() not in ("figma.com", "www.figma.com")
            or len(url) > 4096 or "\\" in url or any(ord(ch) < 32 for ch in url)):
        raise SourceError(invalid)
    ids = query.get("node-id") or query.get("starting-point-node-id")
    node = ids[0].replace("-", ":") if ids else ""
    if ids and (len(ids) != 1 or not _NODE.fullmatch(node)):
        raise SourceError("Figma 节点编号无效，请重新复制画框链接")
    return match[1], node


def _link(key, node):
    return f"https://www.figma.com/design/{key}" + ("?node-id=" + node.replace(":", "-") if node else "")


def canonical_figma_url(url: str) -> str:
    return _link(*parse_link(url))


def _read(response, limit):
    result = bytearray()
    for chunk in response.iter_bytes(65536):
        if len(result) + len(chunk) > limit:
            raise SourceError("Figma 内容过大，请选择更小的画框")
        result.extend(chunk)
    return bytes(result)


def _api(client, token, path, params):
    try:
        with client.stream("GET", "https://api.figma.com/v1/" + path, params=params,
                           headers={"X-Figma-Token": token}, follow_redirects=False) as response:
            if response.status_code in (401, 403):
                raise SourceError("Figma 授权无效或缺少读取权限，请核对账号、授权范围和文件共享设置")
            if response.status_code == 404:
                raise SourceError("Figma 文件不存在或无权访问，请核对链接和文件共享设置")
            if response.status_code == 429:
                delay = response.headers.get("Retry-After", "")
                wait = f"{delay} 秒后" if re.fullmatch(r"\d{1,9}", delay) else "稍后"
                raise SourceError(f"Figma 请求已达限额，请{wait}重试")
            if not response.is_success:
                raise SourceError(f"Figma 服务返回 {response.status_code}，请检查链接或稍后重试")
            data = json.loads(_read(response, _MAX_JSON))
    except (ValueError, httpx.HTTPError, RecursionError):
        raise SourceError("Figma 读取失败，请检查网络或稍后重试") from None
    if not isinstance(data, dict) or data.get("err"):
        raise SourceError("Figma 未返回有效内容，请重新复制画框链接")
    return data


def _render(client, token, key, node, version):
    result = _api(client, token, "images/" + key,
                  {"ids": node, "format": "png", "scale": 1, "version": version})
    images = result.get("images")
    url = images.get(node) if isinstance(images, dict) else None
    if not isinstance(url, str) or not url:
        raise SourceError("Figma 未生成快照，请确认所选节点可正常显示")
    try:
        target = urlsplit(url)
        if target.scheme != "https" or not re.fullmatch(
            r"(?:figma-alpha-api\.s3(?:[.-][a-z0-9-]+)?\.amazonaws\.com|(?:[a-z0-9-]+\.)*figma(?:usercontent)?\.com)",
            target.netloc.lower()
        ):
            raise SourceError("Figma 图片地址异常，已停止下载")
        with client.stream("GET", url, follow_redirects=False) as response:
            if not response.is_success:
                raise SourceError("Figma 快照下载失败，请重试")
            raw = _read(response, _MAX_PNG_MB * 1024**2)
        data, mime = read_screenshot(UploadFile(BytesIO(raw)), _MAX_PNG_MB)
        if mime != "image/png":
            raise SourceError("Figma 图片格式异常，请重试")
        return data
    except HTTPException as e:
        raise SourceError(f"Figma 快照不可用。{e.detail}") from None
    except (ValueError, httpx.HTTPError):
        raise SourceError("Figma 快照下载失败，请稍后重试") from None


def _outline(root, key, whole):
    lines, frames, pending = [], [], [(root, 0, ())]
    remaining = 30000
    while pending and (remaining > 0 or (whole and len(frames) < _MAX_FRAMES)):
        item, depth, path = pending.pop()
        if not isinstance(item, dict) or item.get("visible") is False:
            continue
        kind = item.get("type")
        name = " ".join(str(item.get("name") or "").split())[:200]
        node = str(item.get("id") or "")
        line = ""
        if kind == "TEXT":
            line = "- " + str(item.get("characters") or "")[:1000]
        elif kind in ("CANVAS", "SECTION", "FRAME", "COMPONENT", "COMPONENT_SET", "INSTANCE", "GROUP") and name:
            line = "#" * min(2 + depth, 6) + " " + name
        if remaining > 0 and line:
            lines.append(line[:remaining])
            remaining -= len(line) + 1
        if (whole and kind in ("FRAME", "COMPONENT", "COMPONENT_SET", "INSTANCE")
                and len(frames) < _MAX_FRAMES and _NODE.fullmatch(node)):
            frames.append({"name": " / ".join((*path, name or node)), "url": _link(key, node)})
        if name and kind != "DOCUMENT":
            path = (*path, name)
        if depth < 64:
            pending.extend((child, depth + 1, path) for child in reversed(item.get("children") or []))
    return "\n".join(lines).replace("\x00", ""), frames


def fetch(client, url: str, token: str) -> dict:
    key, node = parse_link(url)
    if not token:
        raise SourceError("Figma 设计稿需要授权，请联系管理员配置 FIGMA_TOKEN")
    if node:
        data = _api(client, token, f"files/{key}/nodes", {"ids": node})
        entry = (data.get("nodes") or {}).get(node)
        root = entry.get("document") if isinstance(entry, dict) else None
    else:
        data = _api(client, token, f"files/{key}", {"depth": 4})
        root = data.get("document")
    if not isinstance(root, dict) or not root:
        raise SourceError("未找到 Figma 设计节点，请在原稿中重新复制画框链接")
    version = str(data.get("version") or "")
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", version):
        raise SourceError("未获取到有效的 Figma 版本，无法保存快照")
    title = str(data.get("name") or "Figma 设计稿")
    if node and root.get("name"):
        title += " · " + str(root["name"])
    title = " ".join(title.replace("\x00", "").split())[:240]
    text, frames = _outline(root, key, not node)
    image = b""
    warning = ""
    if node:
        try:
            image = _render(client, token, key, node, version)
        except SourceError as exc:
            warning = f"未取得画框快照，仅保留设计结构和文字。{exc}"
    else:
        warning = "整份文件仅展示有限层级的结构与画框链接。如需截图，请使用具体画框链接。"
    return dict(title=title, source_url=_link(key, node), file_key=key, node_id=node,
                version=version, last_modified=data.get("lastModified") or "",
                fetched_at=datetime.now(timezone.utc).isoformat(), warning=warning,
                text=text or title, frames=frames, image=image,
                graph=_graph(root, entry if node else data, key, node, version))


def _label(value: str, limit: int = 100) -> str:
    """Graph metadata excludes URLs, asset references, control characters and tokens."""
    name = " ".join(str(value or "").replace("\x00", "").split())
    return re.sub(r"https?://\S+", "（链接）", name, flags=re.I)[:limit]


def _actions(item: dict):
    """Prototype actions can live on a nested child and inside conditional blocks."""
    for interaction in item.get("interactions") or ():
        if not isinstance(interaction, dict):
            continue
        event = interaction.get("trigger")
        trigger = event.get("type") if isinstance(event, dict) else ""
        actions = interaction.get("actions") or [interaction.get("action")]
        stack = [(a, "") for a in reversed(actions) if isinstance(a, dict)] if isinstance(actions, list) else []
        while stack:
            action, branch = stack.pop()
            if not isinstance(action, dict):
                continue
            if action.get("type") == "CONDITIONAL":
                for i, case in reversed(list(enumerate(action.get("conditionalBlocks") or [], 1))):
                    if isinstance(case, dict):
                        stack.extend((a, (branch + f" 分支{i}")[:50])
                                     for a in reversed(case.get("actions") or []))
            elif action.get("type") == "NODE" and action.get("destinationId"):
                kind = action.get("navigation")
                if kind in ("NAVIGATE", "OVERLAY", "SWAP", "SCROLL_TO", "CHANGE_TO"):
                    yield _label(trigger, 32) + branch, kind, action["destinationId"]


def _graph(root: dict, entry: dict, key: str, node: str, version: str) -> dict:
    """Capture only visible frame relationships, never the raw response or the temporary assets."""
    components = entry.get("components") or {}
    warnings = [] if node else ["整份文件仅读取前四层，深层交互请按画框链接导入。"]
    nodes, links, starts = [], [], []
    stack = [(root, None, 0)]
    clipped = False
    while stack and len(nodes) < 50_000:
        item, parent, depth = stack.pop()
        if not isinstance(item, dict) or item.get("visible") is False:
            continue
        index = len(nodes)
        nodes.append((item, parent))
        for start in item.get("flowStartingPoints") or ():
            if isinstance(start, dict) and _NODE.fullmatch(str(start.get("nodeId") or "")):
                if len(starts) < 200:
                    starts.append(start["nodeId"])
                else:
                    clipped = True
        seen = set()
        for trigger, kind, target in _actions(item):
            if len(links) >= 1500:
                clipped = True
                break
            if _NODE.fullmatch(str(target)):
                links.append((index, target, trigger, kind))
                seen.add(target)
        legacy = item.get("transitionNodeID")
        if legacy and _NODE.fullmatch(str(legacy)) and legacy not in seen:
            if len(links) < 1500:
                links.append((index, legacy, "", "LEGACY"))
            else:
                clipped = True
        if depth < 64:
            stack.extend((child, index, depth + 1) for child in reversed(item.get("children") or ()))
        elif item.get("children"):
            clipped = True

    targets = set(starts) | {link[1] for link in links if link[3] != "SCROLL_TO"}
    owner, pages, frames, hashes = [], [], {}, {}
    ref_count = 0
    for index, (item, parent) in enumerate(nodes):
        kind = item.get("type")
        name = _label(item.get("name"))
        id_ = str(item.get("id") or (node if index == 0 else ""))
        frame = owner[parent] if parent is not None else ""
        page = pages[parent] if parent is not None else ""
        if kind == "CANVAS":
            page = name
        pages.append(page)
        # Nested layout frames belong to their enclosing screen, except for explicit destinations.
        boundary = (kind in ("COMPONENT", "COMPONENT_SET") or
                    (kind in ("FRAME", "INSTANCE") and not frame) or id_ in targets or
                    (index == 0 and node and kind not in ("DOCUMENT", "CANVAS", "SECTION")))
        if boundary and _NODE.fullmatch(id_):
            if len(frames) >= 600:
                clipped, frame = True, ""
            else:
                frame = id_
                frames[frame] = dict(id=frame, name=name or frame, page=page, components={})
                hashes[frame] = sha256()
        owner.append(frame)
        if not frame:
            continue
        # Keep a content signature so revisions can be compared without duplicating all layer text.
        properties = {k: v for k, v in item.items() if k not in {
            "children", "exportSettings", "pluginData", "sharedPluginData", "thumbnailUrl",
        }}
        hashes[frame].update(json.dumps(properties, sort_keys=True, ensure_ascii=False).encode())
        component_id = item.get("componentId") if kind == "INSTANCE" else id_ if kind == "COMPONENT" else None
        if component_id:
            component = components.get(component_id) or {}
            published = component.get("key") or ""
            # Raw node IDs are file-local. Only a component key can bridge files.
            component_key = ("key:" + published if re.fullmatch(r"[A-Za-z0-9_-]{1,160}", published)
                             else f"local:{key}:{_label(component_id, 64)}")
            if ref_count < 5000:
                refs = frames[frame]["components"]
                ref_count += component_key not in refs
                refs[component_key] = _label(component.get("name")) or name
            else:
                clipped = True
    for id_, digest in hashes.items():
        frames[id_]["digest"] = digest.hexdigest()

    edges = []
    for index, target, trigger, kind in links:
        if not owner[index]:
            clipped = True
            continue
        source_node = nodes[index][0]
        label = _label(source_node.get("characters") or source_node.get("name") or "未命名控件", 60)
        edges.append(dict(source=owner[index], target=target, kind=kind,
                          trigger=trigger, condition=f"{trigger}「{label}」".strip()))
    if stack or clipped:
        warnings.append("部分图层、连线或组件未能收录，请拆分画框并核对原稿。")
    return dict(file_key=key, node_id=node, version=version, frames=list(frames.values()),
                starts=list(dict.fromkeys(starts))[:200], edges=edges, warnings=warnings)
