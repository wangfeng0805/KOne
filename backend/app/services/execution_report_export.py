"""A signed snapshot and its exact evidence, suitable for offline viewing and printing."""
from __future__ import annotations

import json
import re
from html import escape
from io import BytesIO
from typing import TYPE_CHECKING
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from fastapi import HTTPException
from PIL import Image
from sqlalchemy import tuple_
from sqlalchemy.orm import Session

from ..ai_platform.data_safety import redact_batch
from ..models import User
from . import execution_center as ec, object_storage

if TYPE_CHECKING:
    from .execution_reports import ExecutionReport


MAX_PACKAGE_BYTES = 100 * 1024**2
_IMAGE = re.compile(r"/api/execution/runs/([1-9][0-9]{0,17})/images/([1-9][0-9]{0,17})")
_DECISION = {"hold": "暂缓发布", "conditional": "有条件发布", "release": "建议发布"}
_RESULT = dict(passed="通过", failed="失败", blocked="阻塞", skipped="跳过", review="待复核",
               simulation="模拟", unexecuted="未执行", excluded="范围外", ready="待执行",
               running="执行中", pairing="配对中", paused="暂停", done="已确认")
_MODE = dict(manual="手工", simulation="模拟", live="实测")
_BUG = dict(active="激活", resolved="已解决", closed="已关闭")
_METRICS = dict(total="范围内", verified="已验证", passed="通过", failed="失败", blocked="阻塞",
                skipped="跳过", unexecuted="未执行", review="待复核", simulated="模拟",
                excluded="范围外", pending="后续待核验", active_bugs="激活缺陷", p1_gaps="P1 未通过")


def _require(condition: bool) -> None:
    if not condition:
        raise HTTPException(409, "签核快照中的执行记录或截图缺失、归属不符，请联系管理员核对。")


def _fields(source: dict, names: str) -> dict:
    # Nested attachments, API credentials and storage keys must never follow an allowed field.
    return {key: source[key] for key in names.split() if key in source
            and isinstance(source[key], (str, int, float, type(None)))}


def _snapshot(report: ExecutionReport) -> tuple[dict, dict[int, int]]:
    source = report.snapshot
    scope = _fields(source, "plan_id plan_name customer project version environment decision summary")
    scope["metrics"] = _fields(source["metrics"], " ".join(_METRICS) + " done progress coverage")
    scope["risks"] = [s for s in source.get("risks", []) if isinstance(s, str)]
    scope["batches"] = [_fields(b, "id name") for b in source["batches"]]
    images = {}
    scope["rows"] = []
    for item in source["rows"]:
        row = _fields(item, "case_id case_title case_revision priority product module_name result note pending run_id")
        scope["rows"].append(row)
        row["attempts"] = []
        for original in item["attempts"]:
            run = _fields(original, "id batch_id case_revision case_title state mode version outcome actual precondition")
            row["attempts"].append(run)
            run["steps"] = [_fields(step, "step expected") for step in original.get("steps", [])]
            run["defect"] = _fields(original.get("defect") or {}, "bug_id bug_status fix_version")
            run["retests"] = [_fields(retry, "id version mode state outcome") for retry in original.get("retests", [])]
            run["evidence"] = []
            for evidence in original.get("evidence", []):
                proof = _fields(evidence, "kind title detail ok")
                if evidence.get("image"):
                    m = _IMAGE.fullmatch(str(evidence["image"]))
                    _require(bool(m) and int(m[1]) == run["id"])
                    image_id = int(m[2])
                    _require(images.setdefault(image_id, run["id"]) == run["id"])
                    proof["screenshot"] = f"images/{image_id}.png"
                run["evidence"].append(proof)
    payload = dict(id=report.id, name=report.name, version=report.version, revision=report.revision,
                   signed_at=report.signed_at.isoformat(timespec="seconds") + "Z", signed_by=report.signed_by,
                   residual_risk=report.residual_risk, decision=report.decision, snapshot=scope)
    return redact_batch([payload])[0], images


def _validate_scope(db: Session, user: User, report: ExecutionReport, scope: dict) -> None:
    batch, run = ec.ExecutionBatch, ec.ExecutionRun
    batch_ids = {b["id"] for b in scope["batches"]}
    expected_scope = {key: report.snapshot[key] for key in ("plan_id", "version", "environment", "customer", "project")}
    owned = (db.query(batch.id).filter_by(owner_id=user.id, library_id=report.library_id, **expected_scope)
             .filter(batch.id.in_(batch_ids)))
    _require(batch_ids == {bid for bid, in owned})
    _require(report.snapshot["version"] == report.version)
    expected, retries = {}, {}
    for row in scope["rows"]:
        for attempt in row["attempts"]:
            _require(attempt["batch_id"] in batch_ids and attempt["id"] not in expected)
            expected[attempt["id"]] = (attempt["batch_id"], row["case_id"], attempt["case_revision"])
            for retry in attempt["retests"]:
                parent = (attempt["id"], row["case_id"])
                _require(retries.setdefault(retry["id"], parent) == parent)
        _require(not row.get("run_id") or any(a["id"] == row["run_id"] for a in row["attempts"]))
    ids = sorted(expected.keys() | retries.keys())
    for start in range(0, len(ids), 500):
        part = ids[start:start + 500]
        rows = (db.query(run.id, run.batch_id, run.case_id, run.case_revision, run.parent_id)
                .join(batch).filter(run.id.in_(part), batch.owner_id == user.id,
                                    batch.library_id == report.library_id, batch.plan_id == scope["plan_id"]).all())
        _require(len(rows) == len(part))
        for rid, bid, cid, revision, parent in rows:
            if rid in expected:
                _require(expected[rid] == (bid, cid, revision))
            if rid in retries:
                _require(retries[rid] == (parent, cid))


def _png(key: str, data: bytes | None) -> bytes:
    if key:
        _require(key.startswith("kone/v1/execution/"))
        data = object_storage.read_file(key)
    try:
        if not data or len(data) > 2 * 1024**2 or not data.endswith(b"\0\0\0\0IEND\xaeB\x60\x82"):
            raise ValueError
        with Image.open(BytesIO(data), formats=["PNG"]) as image:
            if image.width * image.height > 12_000_000 or image.is_animated:
                raise ValueError
            image.verify()
    except (ValueError, OSError, SyntaxError, Image.DecompressionBombError):
        raise HTTPException(503, "报告截图损坏或不可用，请联系管理员核对存储。") from None
    return data


_STYLE = """
*{box-sizing:border-box}
body{font:15px/1.65 system-ui,sans-serif;color:#1b304a;max-width:960px;margin:auto;padding:4vw;overflow-wrap:anywhere}
header{border-bottom:3px solid #18665e;padding-bottom:16px}
h1,h2,h3,h4,p,ol{margin:.4em 0}
h1{font-size:1.8em}h2{font-size:1.25em;margin-top:1.3em}h3{font-size:1.05em}
p{white-space:pre-wrap}
small,figcaption{color:#475c76;font-size:.9em}
strong,.passed,.release{color:#145f58}
.failed,.hold{color:#a33025}.conditional,.blocked,.review{color:#885211}
header p,article,section{border-top:1px solid #cedce4;padding:10px 0}
header p{margin-top:15px}
ul{display:flex;flex-wrap:wrap;gap:.5em 1.4em;padding:0;list-style:none}
li{font-variant-numeric:tabular-nums}
section{margin-left:1em}
figure{margin:1em 0}img{max-width:100%;max-height:70vh;object-fit:contain}
@page{size:A4;margin:16mm}
@media print{body{padding:0;font-size:10pt}h1,h2,h3,h4,figcaption{break-after:avoid}figure,li{break-inside:avoid}img{max-height:185mm}}
"""


def _text(value: object) -> str:
    return escape(str(value)) if value is not None and value != "" else "—"


def _attempt(run: dict) -> str:
    outcome = _RESULT.get(run.get("outcome")) or _RESULT.get(run.get("state"))
    parts = [f'<section><h4>执行 #{_text(run["id"])} · {_text(_MODE.get(run["mode"]))} · {_text(outcome)}</h4>',
             f'<small>批次 #{_text(run["batch_id"])} · 用例修订 R{_text(run["case_revision"])} · '
             f'{_text(_RESULT.get(run["state"]))}</small>']
    if run.get("precondition"):
        parts.append(f'<p>前置条件　{_text(run["precondition"])}</p>')
    if run["steps"]:
        parts.append("<ol>")
        for step in run["steps"]:
            parts.append(f'<li>{_text(step.get("step"))}<br><small>预期　{_text(step.get("expected"))}</small></li>')
        parts.append("</ol>")
    parts.append(f'<p>实际结果　{_text(run.get("actual"))}</p>')
    for proof in run["evidence"]:
        parts.append(f'<figure><figcaption>{_text(proof.get("title"))} · {_text(proof.get("detail"))}</figcaption>')
        if "screenshot" in proof:
            parts.append(f'<img src="{_text(proof["screenshot"])}" alt="{_text(proof.get("title"))}">')
        parts.append("</figure>")
    defect = run["defect"]
    if defect.get("bug_id"):
        parts.append(f'<p>Bug #{_text(defect["bug_id"])} · {_text(_BUG.get(defect.get("bug_status")))}'
                     f' · 修复版本 {_text(defect.get("fix_version"))}</p>')
    for retry in run["retests"]:
        result = _RESULT.get(retry.get("outcome")) or _RESULT.get(retry.get("state"))
        parts.append(f'<p>复测 #{_text(retry["id"])} · {_text(retry.get("version"))} · '
                     f'{_text(_MODE.get(retry.get("mode")))} · {_text(result)} · {_text(_RESULT.get(retry.get("state")))}</p>')
    return "".join(parts) + "</section>"


def _html(doc: dict) -> bytes:
    scope = doc["snapshot"]
    counts = scope["metrics"]
    title = _text(doc["name"])
    signed_at = doc["signed_at"].replace("T", " ").replace("Z", " UTC")
    parts = [f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src 'self' file:; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><style>{_STYLE}</style></head><body><header>
<small>KASI ONE　/　测试报告 #{_text(doc["id"])} · R{_text(doc["revision"])}</small>
<h1>{title}</h1><strong>{_text(doc["version"])} · {_text(scope.get("environment"))}</strong>
<p>测试计划　{_text(scope.get("plan_name"))}　·　客户 {_text(scope.get("customer"))}　·　项目 {_text(scope.get("project"))}</p>
</header><h2>签核意见 · <span class="{_text(doc["decision"])}">{_text(_DECISION.get(doc["decision"]))}</span></h2>
<small>{_text(doc["signed_by"])}　·　{_text(signed_at)}　·　此意见仅用于测试评估</small>
<p>剩余风险　{_text(doc["residual_risk"])}</p>
<h2>执行进度 {_text(counts.get("progress"))}%　·　实际验证覆盖率 {_text(counts.get("coverage"))}%</h2><ul>"""]
    for key, label in _METRICS.items():
        if key in counts:
            parts.append(f'<li>{label} <b class="{key}">{_text(counts[key])}</b></li>')
    parts.append('</ul><h2>风险与建议</h2>')
    parts.append(f'<p>看板建议　{_text(_DECISION.get(scope.get("decision")))}</p>')
    for risk in scope["risks"]:
        parts.append(f'<p>• {_text(risk)}</p>')
    if scope.get("summary"):
        parts.append(f'<p>AI 建议　{_text(scope["summary"])}</p>')
    parts.append('<h2>用例与执行证据</h2>')
    parts.append('<p>纳入批次　' + '、'.join(f'#{_text(b["id"])} {_text(b.get("name"))}' for b in scope["batches"]) + '</p>')
    for row in scope["rows"]:
        parts.append(f'<article><h3>#{_text(row["case_id"])}　{_text(row.get("case_title"))} · '
                     f'<span class="{_text(row["result"])}">{_text(_RESULT.get(row["result"]))}</span></h3>'
                     f'<small>{_text(row.get("product"))} / '
                     f'{_text(row.get("module_name"))} · 用例修订 R{_text(row.get("case_revision"))}</small>')
        if row.get("run_id"):
            parts.append(f'<p>结论依据　执行 #{_text(row["run_id"])}</p>')
        if row.get("note"):
            parts.append(f'<p>{_text(row["note"])}</p>')
        parts.extend(_attempt(run) for run in row["attempts"])
        parts.append("</article>")
    return ("".join(parts) + "</body></html>").encode()


def build_package(db: Session, user: User, report: ExecutionReport) -> bytes:
    if report.owner_id != user.id:
        raise HTTPException(404, "报告不存在")
    _require(report.status == "signed" and report.signed_at is not None)
    doc, images = _snapshot(report)
    _validate_scope(db, user, report, doc["snapshot"])
    buffer, total = BytesIO(), 0

    def check_size(size: int) -> None:
        if size > MAX_PACKAGE_BYTES:
            raise HTTPException(413, "报告及证据超过 100 MiB，请缩小测试范围后重新生成并签核。")

    def write(name: str, data: bytes) -> None:
        nonlocal total
        total += len(data)
        check_size(total)
        # ZipInfo uses a fixed timestamp. Never use a user-provided string as a path.
        item = ZipInfo(name)
        item.compress_type = ZIP_STORED if name.endswith(".png") else ZIP_DEFLATED
        archive.writestr(item, data)

    image = ec.ExecutionImage
    with ZipFile(buffer, "w") as archive:
        write("report.json", json.dumps(doc, ensure_ascii=False, sort_keys=True, indent=2).encode())
        write("report.html", _html(doc))
        ids = sorted(images)
        for start in range(0, len(ids), 8):
            part = [(key, images[key]) for key in ids[start:start + 8]]
            rows = (db.query(image.id, image.object_key, image.data)
                    .filter(tuple_(image.id, image.run_id).in_(part)).order_by(image.id).all())
            _require(len(rows) == len(part))
            for image_id, key, data in rows:
                write(f"images/{image_id}.png", _png(key, data))
    check_size(buffer.tell())
    return buffer.getvalue()
