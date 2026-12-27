"""PRD diagram evidence, conservative design coverage and local document images.

No network, rendering of untrusted Mermaid, database or model access here.
"""
from collections import Counter, defaultdict
from collections.abc import Iterator
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from zipfile import ZipFile, is_zipfile

from PIL import Image
from pypdf import PdfReader

MAX_IMAGES = 80
MAX_IMAGE_BYTES = 20 * 1024**2
MAX_TOTAL_BYTES = 100 * 1024**2
MAX_UNPACKED = 128 * 1024**2
_MAX_EDGES = 2000
_HEADER = re.compile(r"^(?:graph|flowchart)\s+(?:TD|TB|LR|RL|BT)\b", re.I)
_FENCE = re.compile(r"^(~~~+|\x60{3,})\s*mermaid\s*$", re.I)
_META = "%% @kone-diagram "
_ID = re.compile(r"[\w]+(?:-(?![-.>])[\w]+)*")
_NODE = re.compile(
    r'(?P<id>[\w]+(?:-(?![-.>])[\w]+)*)\s*'
    r'(?P<shape>\[(?:[^]\n"]|"[^"]*")*\]|\{+(?:[^}\n"]|"[^"]*")*\}+|\(+(?:[^)\n"]|"[^"]*")*\)+)?'
)
_ARROW = re.compile(
    r'(?:(<-->|<-\.->|<==>|-->|-\.->|==>|---|-\.-|===)\s*(?:\|([^|]*)\|)?'
    r'|--\s*([^;\n]{1,240}?)\s*-->)\s*'
)


def _blocks(text: str) -> Iterator[tuple[int, str, bool]]:
    """Yield original line numbers. Ignore code fences that are not diagrams."""
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        start = i
        head = lines[i].strip()
        i += 1
        if match := _FENCE.fullmatch(head):
            while i < len(lines) and lines[i].strip() != match[1]:
                i += 1
            yield start + 1, "\n".join(lines[start + 1:i]), True
            i += 1
        elif head.startswith(('~~~', '\x60\x60\x60')):
            while i < len(lines) and not lines[i].strip().startswith(head[:3]):
                i += 1
            for idx in range(start, min(len(lines), i + 1)):
                yield idx + 1, lines[idx], False
            i += 1
        elif _HEADER.match(head) or head.startswith(_META):
            while i < len(lines) and lines[i].strip() and not lines[i].startswith(("#", "\x60\x60\x60", "~~~")):
                i += 1
            yield start + 1, "\n".join(lines[start:i]), True
        else:
            yield i, lines[start], False


def _plain(value: object, size: int = 240) -> str:
    return " ".join(str(value or "").split())[:size]


def _read(body: str, prefix: str) -> dict:
    labels, decisions, edges, warnings, residual = {}, set(), [], [], []

    def link(start: str, end: str, cond: str, arrow: str = "end") -> None:
        if arrow == "none":
            warnings.append(f"{start} 与 {end} 无箭头，方向待确认")
            residual.append(f"方向待确认：{start} — {_plain(cond)} — {end}")
            return
        edges.append(dict(source=start, target=end, condition=_plain(cond)))
        if arrow == "both":
            edges.append(dict(source=end, target=start, condition=_plain(cond)))

    for line in reversed(body.splitlines()):
        if not line.strip().startswith(_META):
            continue
        try:
            meta = json.loads(line.strip()[len(_META):])
            if not isinstance(meta["nodes"], list) or not isinstance(meta["edges"], list):
                raise ValueError
            for n in meta["nodes"][:120]:
                if not isinstance(n, dict) or not _ID.fullmatch(str(n.get("id", ""))):
                    raise ValueError
                ident = str(n["id"])
                labels[ident] = _plain(n.get("text")) or ident
                if n.get("type") == "diamond":
                    decisions.add(ident)
            if not labels:
                raise ValueError
            for e in meta["edges"][:220]:
                if not isinstance(e, dict) or e.get("from") not in labels or e.get("to") not in labels:
                    warnings.append("连线缺少起点或终点，需核对原图")
                    continue
                link(e["from"], e["to"], e.get("label"), e.get("arrow", "end"))
            if len(meta["nodes"]) > 120 or len(meta["edges"]) > 220:
                warnings.append("原生图超过编辑器节点或连线上限，需拆图核验")
        except (ValueError, KeyError, TypeError, RecursionError):
            warnings.append("原生图数据异常，已尝试按 Mermaid 解析")
            labels.clear()
            edges.clear()
            decisions.clear()
        break

    if not labels:
        # Recognise the editor's flowchart subset. Preserve unsupported syntax for review.
        for raw in body.splitlines():
            line = raw.strip()
            if line.startswith(("%%", "style ", "classDef ", "class ", "linkStyle ")):
                continue
            for statement in line.split(";"):
                s = _HEADER.sub("", statement.strip()).strip()
                if not s:
                    continue
                if s.startswith(("subgraph ", "direction ")) or s == "end":
                    residual.append(s)
                    continue
                start, offset, condition, arrow = "", 0, "", "end"
                while offset < len(s) and len(edges) < _MAX_EDGES:
                    m = _NODE.match(s, offset)
                    if not m:
                        break
                    ident, shape = m.groups()
                    if shape:
                        quoted = re.search(r'"([^"]*)"', shape)
                        label = quoted[1] if quoted else shape[1:-1]
                        labels[ident] = _plain(label) or ident
                        if shape.startswith("{"):
                            decisions.add(ident)
                    elif not start and m.end() == len(s):
                        break
                    else:
                        labels.setdefault(ident, ident)
                    if start:
                        link(start, ident, condition, arrow)
                    offset = m.end()
                    if not s[offset:].strip():
                        offset = len(s)
                        break
                    edge = _ARROW.match(s, offset + len(s[offset:]) - len(s[offset:].lstrip()))
                    if not edge or edge.end() == len(s):
                        break
                    op, label, inline = edge.groups()
                    arrow = ("both" if op and op.startswith("<") else
                             "none" if op in ("---", "-.-", "===") else "end")
                    start, offset, condition = ident, edge.end(), label or inline or ""
                if offset < len(s):
                    residual.append(s)
                    warnings.append("部分 Mermaid 语法未识别，已保留原文供核对")

    nodes = [dict(id=prefix + k, label=v, decision=k in decisions) for k, v in labels.items()]
    rules = []
    connected = set()
    for e in edges:
        a, b = e["source"], e["target"]
        connected.update((a, b))
        condition = f'（{e["condition"]}）' if e["condition"] else ""
        rules.append(f"{labels[a]} [{prefix}{a}] {condition} → {labels[b]} [{prefix}{b}]")
        e.update(source=prefix + a, target=prefix + b)
    rules.extend(f"{v} [{prefix}{k}]" for k, v in labels.items() if k not in connected)
    return dict(nodes=nodes, edges=edges, text="\n".join([*rules, *residual]),
                warnings=list(dict.fromkeys(warnings)))


def extract(text: str) -> dict:
    """Read diagrams only, without inventing edges between different flowcharts."""
    out = dict(nodes=[], edges=[], warnings=[])
    sections = []
    for number, body, diagram in _blocks(text):
        if not diagram:
            continue
        if len(sections) >= 100 or len(out["edges"]) >= _MAX_EDGES:
            out["warnings"].append("流程图或分支数量过多，请拆分文档")
            break
        one = _read(body, f"F{len(sections)+1}_" if sections else "")
        for key in out:
            out[key].extend(one[key])
        sections.append(f"流程（第 {number} 行）\n" + one["text"])
    out["text"] = "\n\n".join(sections)
    return out


def index_lines(text: str) -> Iterator[tuple[int, str, bool]]:
    """Keep a condition and both endpoints in the same passage, without layout JSON."""
    count = 0
    for number, body, diagram in _blocks(text):
        if not diagram:
            yield number, body, False
            continue
        count += 1
        graph = _read(body, f"F{count}_" if count > 1 else "")
        for line in graph["text"].splitlines():
            yield number, line, True


def coverage(graph: dict, points: list[str]) -> dict:
    """Count only designed transitions. Never imply the tests have executed."""
    labels = {n["id"]: n["label"] for n in graph.get("nodes", [])}
    warnings = list(graph.get("warnings") or [])
    outgoing = defaultdict(list)
    totals = Counter(labels.values())
    uncovered = []
    seen = set()
    citations = set(re.findall(r"\[流程-[a-f0-9]{12}\]", "\n".join(points)))
    def names_branch(point: str, start: str, end: str, condition: str) -> bool:
        if "流程-" in point or start not in point:
            return False
        after_start = point.split(start, 1)[1]
        # "是" inside "是否支付" is part of the node, not the chosen branch.
        return end in after_start and condition in after_start.split(end, 1)[0]

    for edge in graph.get("edges", []):
        a, b = edge.get("source"), edge.get("target")
        cond = _plain(edge.get("condition"))
        if a not in labels or b not in labels:
            warnings.append("存在未识别的连线端点，请对照原图核对")
            continue
        left, right = labels[a], labels[b]
        key = (a, left, cond, b, right)
        if key in seen:
            continue
        seen.add(key)
        outgoing[a].append(cond)
        digest = sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()[:12]
        ref = f"[流程-{digest}]"
        matched = (ref in citations or
                   (left != right and min(len(left), len(right)) >= 2 and totals[left] == totals[right] == 1
                    and any(names_branch(p, left, right, cond) for p in points)))
        if not matched:
            condition = f"（{cond}）" if cond else ""
            uncovered.append(dict(source=a, target=b, condition=cond, ref=ref,
                                  point=f"验证 {left}{condition} → {right} {ref}"))
    for n in graph.get("nodes", []):
        branches = outgoing.get(n["id"], [])
        if (n.get("decision") or n.get("type") == "diamond" or
                n["label"].endswith(("?", "？"))) and len(branches) < 2:
            warnings.append(f"判断「{n['label']}」缺少其他或异常分支，请核实")
        if len(branches) > 1 and (not all(branches) or len(set(branches)) < len(branches)):
            warnings.append(f"「{n['label']}」分支条件缺失或重复，请确认异常去向")
    total = len(seen)
    covered = total - len(uncovered)
    return dict(total=total, covered=covered, rate=round(100 * covered / total, 1) if total else 0,
                uncovered=uncovered, warnings=list(dict.fromkeys(warnings)))


def check_office(archive: ZipFile) -> None:
    if len(archive.filelist) > 10000 or sum(i.file_size for i in archive.infolist()) > MAX_UNPACKED:
        raise ValueError("文档超过 10000 个文件或解压后超过 128 MB，请分拆")


def _embedded(data: bytes, suffix: str) -> Iterator[tuple[str, bytes]]:
    if suffix in (".docx", ".doc") and is_zipfile(BytesIO(data)):
        with ZipFile(BytesIO(data)) as archive:
            check_office(archive)
            media = [info for info in archive.infolist()
                     if info.filename.startswith("word/media/") and not info.is_dir()]
            for idx, item in enumerate(media[:MAX_IMAGES], 1):
                label = f"Word 内嵌图片 {idx}"
                if item.file_size > MAX_IMAGE_BYTES:
                    yield f"{label}超过 20 MB，已跳过", b""
                    continue
                yield label, archive.read(item)
            if len(media) > MAX_IMAGES:
                yield f"已达到 {MAX_IMAGES} 张图片上限，余下图片请分拆后上传", b""
    elif suffix == ".pdf":
        reader = PdfReader(BytesIO(data))
        renderer = shutil.which("pdftoppm")
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / "input.pdf"
            source.write_bytes(data)
            for num, page in enumerate(reader.pages[:MAX_IMAGES], 1):
                label = f"PDF 第 {num} 页"
                try:
                    if not len(page.images) and len((page.extract_text() or "").strip()) >= 40:
                        continue
                    if renderer:
                        # Render one complete page to preserve coordinates and vector arrows.
                        result = subprocess.run(
                            [renderer, "-f", str(num), "-l", str(num), "-singlefile",
                             "-scale-to", "3500", "-png", str(source)],
                            check=True, timeout=20, capture_output=True)
                        yield label, result.stdout
                        continue
                except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
                    pass
                yield f"{label}未能整页渲染，仅尝试提取内嵌图片，请核对原稿", b""
                try:
                    for i, picture in enumerate(page.images, 1):
                        yield f"{label} 图片 {i}", picture.data
                except Exception:
                    yield f"{label}内嵌图片无法提取", b""
            if len(reader.pages) > MAX_IMAGES:
                yield f"已达到 {MAX_IMAGES} 页上限，余下页面请分拆后上传", b""


def images(data: bytes, filename: str) -> Iterator[tuple[str, bytes]]:
    """Yield a location and validated raster. A warning uses an empty payload."""
    count = total = 0
    try:
        for label, raw in _embedded(data, Path(filename).suffix.lower()):
            if not raw:
                yield label, b""
                continue
            count += 1
            total += len(raw)
            if count > MAX_IMAGES or total > MAX_TOTAL_BYTES:
                yield "内嵌图片累计大小或数量达到上限，请分拆文档", b""
                return
            try:
                if len(raw) > MAX_IMAGE_BYTES:
                    raise ValueError
                with Image.open(BytesIO(raw)) as image:
                    if image.width * image.height > 64_000_000:
                        raise ValueError
                    if image.format not in {"PNG", "JPEG"}:
                        buf = BytesIO()
                        image.convert("RGB").save(buf, "PNG")
                        raw = buf.getvalue()
                        if len(raw) > MAX_IMAGE_BYTES:
                            raise ValueError
                    else:
                        image.verify()
                yield label, raw
            except (OSError, ValueError, Image.DecompressionBombError, SyntaxError):
                yield f"{label}格式异常或超过 20 MB、6400 万像素，请核验原图", b""
    except Exception:
        yield "文档图片提取未完成，请检查文件格式、加密或解压限制", b""

