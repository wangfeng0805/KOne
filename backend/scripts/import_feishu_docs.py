#!/usr/bin/env python3
"""低频串行拉取禅道 2025/2026 关联的飞书云文档（wiki / docx / doc），落盘本地并幂等入库 KOne 归档池。"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.db import SessionLocal
from app.models import ArchiveDocument
from app.services import archive_knowledge as ak, external_docs as ext
from app.services.audit import record
from app.services import object_storage

FEISHU_RE = re.compile(r"https?://([a-z0-9.-]+)/(wiki|docx|docs|doc)/([A-Za-z0-9]+)")
ZENTAO_DIR = Path("/Users/admin/Desktop/yuque/禅道/需求")
SAVE_DIR = Path("/Users/admin/Desktop/yuque/禅道/关联文档/feishu")
CKPT_PATH = SAVE_DIR / "_checkpoint.jsonl"


def load_feishu_targets() -> list[dict]:
    by_key: dict[tuple[str, str], dict] = {}
    for name in ("禅道需求_2025.json", "禅道需求_2026.json"):
        p = ZENTAO_DIR / name
        if not p.exists():
            continue
        for r in json.loads(p.read_text(encoding="utf-8")):
            story = {
                "id": str(r.get("id") or ""),
                "title": str(r.get("title") or "")[:120],
                "year": str(r.get("year_project") or ""),
                "product": str(r.get("product_name") or ""),
                "status": str(r.get("status") or ""),
                "status_label": str(r.get("status_label") or ""),
                "closed_reason": str(r.get("closed_reason") or ""),
                "url": str(r.get("url") or ""),
                "opened_date": str(r.get("opened_date") or "")[:10],
            }
            for u in r.get("feishu_links") or []:
                m = FEISHU_RE.search(u or "")
                if not m:
                    continue
                host, typ, token = m.group(1), m.group(2), m.group(3)
                clean_url = f"https://{host}/{typ}/{token}"
                key = (typ, token)
                item = by_key.setdefault(key, {
                    "type": typ, "token": token, "url": clean_url,
                    "stories": [], "latest_date": "",
                })
                if not any(s["id"] == story["id"] for s in item["stories"]):
                    item["stories"].append(story)
                if story["opened_date"] > item["latest_date"]:
                    item["latest_date"] = story["opened_date"]
    targets = list(by_key.values())
    targets.sort(key=lambda x: (-len(x["stories"]), x["latest_date"]), reverse=False)
    targets.sort(key=lambda x: (x["latest_date"], len(x["stories"])), reverse=True)
    return targets


def parse_date(s: str) -> datetime:
    if s and len(s) >= 10:
        try:
            return datetime.strptime(s[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def safe_filename(title: str, token: str) -> str:
    clean = re.sub(r'[\\/:*?"<>|\s]+', "_", (title or "飞书文档").strip())[:60].strip("_")
    return f"{clean}_{token[:10]}.md"


def main() -> None:
    SAVE_DIR.mkdir(parents=True, exist_ok=True)
    targets = load_feishu_targets()
    done: dict[str, dict] = {}
    if CKPT_PATH.exists():
        with CKPT_PATH.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                if obj.get("ok"):
                    done[obj["url"]] = obj

    print(f"飞书云文档目标总数：{len(targets)} 篇（已缓存成功 {len(done)} 篇）", flush=True)
    results = list(done.values())
    ok_cnt = len(done)
    fail_cnt = 0
    failures: list[dict] = []

    for idx, t in enumerate(targets, 1):
        url = t["url"]
        if url in done:
            continue
        title, text, err = "", "", ""
        for attempt in range(3):
            try:
                res = ext.fetch_feishu(url)
                title = (res.get("title") or "飞书文档").strip()
                text = (res.get("text") or "").replace("\x00", "").strip()
                err = ""
                break
            except Exception as e:
                err = str(e)
                if any(k in err.lower() for k in ("429", "timeout", "timed out", "connection", "502", "503", "504")):
                    time.sleep(2.5 * (attempt + 1))
                    continue
                break

        if not err and text:
            fname = safe_filename(title, t["token"])
            fpath = SAVE_DIR / fname
            fpath.write_text(f"# {title}\n\n> 来源：{url}\n\n{text}\n", encoding="utf-8")
            rec = {
                "ok": True, "url": url, "type": t["type"], "token": t["token"],
                "title": title, "file": str(fpath), "chars": len(text),
                "latest_date": t["latest_date"], "stories": t["stories"],
            }
            with CKPT_PATH.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            results.append(rec)
            ok_cnt += 1
        else:
            fail_cnt += 1
            failures.append({"url": url, "type": t["type"], "error": err, "stories": [s["id"] for s in t["stories"]]})
        if idx % 10 == 0 or idx == len(targets):
            print(f"  进度 {idx}/{len(targets)} · 成功 {ok_cnt} · 失败 {fail_cnt}", flush=True)
        time.sleep(0.45)

    # Upsert all successful Feishu docs into KOne ArchiveDocument
    imported, updated, unchanged = 0, 0, 0
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        existing = {
            row.source_key: row
            for row in db.query(ArchiveDocument).filter_by(library_id=1, source_type="feishu").all()
        }
        for rec in results:
            fpath = Path(rec["file"])
            body = fpath.read_text(encoding="utf-8") if fpath.exists() else ""
            # Strip our own 2-line header for cleaner excerpt/body
            body_clean = re.sub(r"^# [^\n]+\n\n> 来源：[^\n]+\n\n", "", body, count=1).strip()
            title = rec["title"][:512]
            stories = rec.get("stories") or []
            prod, proj = "", ""
            for s in stories:
                p = s.get("product") or ""
                if p.startswith("【标准产品】") and not prod:
                    prod = p.removeprefix("【标准产品】").strip()[:128]
                elif p.startswith("【定制】") and not proj:
                    proj = p.removeprefix("【定制】").strip()[:128]
            doc_type, is_log, inf_prod, inf_proj = ak._infer_doc_meta("飞书关联文档", "", title)
            prod = prod or inf_prod
            proj = proj or inf_proj
            dt = parse_date(rec.get("latest_date") or "")
            digest = hashlib.sha256((title + "\n" + body_clean).encode("utf-8")).hexdigest()
            skey = f"feishu:{rec['type']}:{rec['token']}"
            excerpt = ak._clean_excerpt(body_clean, 280)
            cancelled = {"cancel", "willnotdo", "duplicate"}
            suspect = bool(stories) and all((s.get("closed_reason") or "").lower() in cancelled for s in stories)

            row = existing.get(skey)
            if row is None:
                row = ArchiveDocument(
                    library_id=1, source_key=skey, source_type="feishu",
                    repo="飞书关联文档", doc_type=doc_type, is_release_log=is_log,
                    title=title, folder_path=f"飞书/{rec['type']}", slug=rec["token"][:128],
                    url=rec["url"], local_path=str(fpath), product=prod, project=proj,
                    doc_updated_at=dt, doc_created_at=dt, status="unverified",
                    deprecation_note="", linked_stories=stories, suspect_deprecated=suspect,
                    body_text=body_clean, excerpt=excerpt, char_count=len(body_clean),
                    content_hash=digest, imported_at=now,
                )
                db.add(row)
                existing[skey] = row
                imported += 1
            elif row.content_hash != digest or (row.linked_stories or []) != stories:
                row.title = title
                row.body_text = body_clean
                row.excerpt = excerpt
                row.char_count = len(body_clean)
                row.content_hash = digest
                row.linked_stories = stories
                row.local_path = str(fpath)
                row.imported_at = now
                updated += 1
            else:
                unchanged += 1
                continue
            object_storage.sync_archive(db, row)
        record(db, "admin", "批量补录飞书关联文档", "飞书云文档",
               f"成功 {ok_cnt} / 失败 {fail_cnt} · 入库新增 {imported} / 更新 {updated}")
        db.commit()

    report_path = SAVE_DIR / "_result.json"
    report_path.write_text(json.dumps({
        "total": len(targets), "ok": ok_cnt, "failed": fail_cnt,
        "imported": imported, "updated": updated, "unchanged": unchanged,
        "failures": failures,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"FEISHU_DONE total={len(targets)} ok={ok_cnt} failed={fail_cnt} imported={imported} updated={updated} unchanged={unchanged}", flush=True)
    if failures:
        print("FAILURES_SAMPLE:", json.dumps(failures[:10], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
