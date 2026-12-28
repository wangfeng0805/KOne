#!/usr/bin/env python3
"""通过本机已连接的 Chrome 语雀助手（/api/documents/read），低频串行补齐缺失的语雀文档并入库 KOne 归档池。"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.db import SessionLocal
from app.models import ArchiveDocument, Attachment, User
from app.services import archive_knowledge as ak
from app.services.audit import record
from app.services import object_storage
from app.services.auth import create_token

YUQUE_RE = re.compile(r"https?://(?:www\.)?yuque\.com/(?:g/)?([^/\s?#]+)/([^/\s?#]+)/([^/\s?#]+)")
ZENTAO_DIR = Path("/Users/admin/Desktop/yuque/禅道/需求")
SAVE_DIR = Path("/Users/admin/Desktop/yuque/禅道/关联文档/yuque")
CKPT_PATH = SAVE_DIR / "_checkpoint.jsonl"
API_BASE = "http://127.0.0.1:8000"


def load_missing_yuque() -> list[dict]:
    with SessionLocal() as db:
        existing_slugs = {s for (s,) in db.query(ArchiveDocument.slug).filter(ArchiveDocument.slug != "").all()}
        existing_urls = {u for (u,) in db.query(ArchiveDocument.url).filter(ArchiveDocument.url != "").all()}

    by_slug: dict[str, dict] = {}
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
            for u in r.get("yuque_links") or []:
                m = YUQUE_RE.search(u or "")
                if not m:
                    continue
                owner, repo, slug = m.group(1), m.group(2), m.group(3)
                clean_url = f"https://www.yuque.com/{owner}/{repo}/{slug}"
                if slug in existing_slugs or clean_url in existing_urls:
                    continue
                item = by_slug.setdefault(slug, {
                    "slug": slug, "ns": f"{owner}/{repo}", "url": clean_url,
                    "stories": [], "latest_date": "",
                })
                if not any(s["id"] == story["id"] for s in item["stories"]):
                    item["stories"].append(story)
                if story["opened_date"] > item["latest_date"]:
                    item["latest_date"] = story["opened_date"]

    targets = list(by_slug.values())
    targets.sort(key=lambda x: (x["latest_date"], len(x["stories"])), reverse=True)
    return targets


def parse_date(s: str) -> datetime:
    if s and len(s) >= 10:
        try:
            return datetime.strptime(s[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def safe_filename(title: str, slug: str) -> str:
    clean = re.sub(r'[\\/:*?"<>|\s]+', "_", (title or "语雀文档").strip())[:60].strip("_")
    return f"{clean}_{slug[:12]}.md"


def upsert_one(rec: dict, body_text: str) -> str:
    now = datetime.now(timezone.utc)
    title = (rec["title"] or rec["slug"])[:512]
    stories = rec.get("stories") or []
    repo = "Antank产品文档" if rec["ns"] == "gebiao/kmdpen" else f"语雀补录/{rec['ns']}"
    prod, proj = "", ""
    for s in stories:
        p = s.get("product") or ""
        if p.startswith("【标准产品】") and not prod:
            prod = p.removeprefix("【标准产品】").strip()[:128]
        elif p.startswith("【定制】") and not proj:
            proj = p.removeprefix("【定制】").strip()[:128]
    doc_type, is_log, inf_prod, inf_proj = ak._infer_doc_meta(repo, "语雀增量补录", title)
    prod = prod or inf_prod
    proj = proj or inf_proj
    dt = parse_date(rec.get("latest_date") or "")
    digest = hashlib.sha256((title + "\n" + body_text).encode("utf-8")).hexdigest()
    skey = f"yuque_sync:{rec['ns']}:{rec['slug']}"[:256]
    excerpt = ak._clean_excerpt(body_text, 280)
    cancelled = {"cancel", "willnotdo", "duplicate"}
    suspect = bool(stories) and all((s.get("closed_reason") or "").lower() in cancelled for s in stories)

    with SessionLocal() as db:
        row = db.query(ArchiveDocument).filter_by(library_id=1, source_key=skey).first()
        if row is None:
            row = ArchiveDocument(
                library_id=1, source_key=skey, source_type="yuque",
                repo=repo[:128], doc_type=doc_type, is_release_log=is_log,
                title=title, folder_path="语雀增量补录", slug=rec["slug"][:128],
                url=rec["url"], local_path=rec["file"][:1024], product=prod, project=proj,
                doc_updated_at=dt, doc_created_at=dt, status="unverified",
                deprecation_note="", linked_stories=stories, suspect_deprecated=suspect,
                body_text=body_text, excerpt=excerpt, char_count=len(body_text),
                content_hash=digest, imported_at=now,
            )
            db.add(row)
            object_storage.sync_archive(db, row)
            db.commit()
            return "imported"
        elif row.content_hash != digest or (row.linked_stories or []) != stories:
            row.title = title
            row.body_text = body_text
            row.excerpt = excerpt
            row.char_count = len(body_text)
            row.content_hash = digest
            row.linked_stories = stories
            row.local_path = rec["file"][:1024]
            row.imported_at = now
            object_storage.sync_archive(db, row)
            db.commit()
            return "updated"
        return "unchanged"


def main() -> None:
    SAVE_DIR.mkdir(parents=True, exist_ok=True)
    with SessionLocal() as db:
        admin = db.query(User).filter_by(username="admin").first()
        token = create_token(admin)

    targets = load_missing_yuque()
    done: dict[str, dict] = {}
    if CKPT_PATH.exists():
        with CKPT_PATH.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                if obj.get("ok"):
                    done[obj["slug"]] = obj

    print(f"缺失语雀目标总数：{len(targets)} 篇（已缓存成功 {len(done)} 篇）", flush=True)
    headers = {"Authorization": f"Bearer {token}"}
    ok_cnt = 0
    fail_cnt = 0
    imported = 0
    failures: list[dict] = []
    consec_disconnect = 0

    with httpx.Client(timeout=120.0) as client:
        for idx, t in enumerate(targets, 1):
            slug = t["slug"]
            if slug in done:
                ok_cnt += 1
                continue
            url = t["url"]
            title, text, err = "", "", ""
            att_id = None
            try:
                r = client.post(f"{API_BASE}/api/documents/read", headers=headers, json={"url": url})
                if r.status_code == 200:
                    data = r.json()
                    src = (data.get("sources") or [data])[0] if isinstance(data, dict) else {}
                    att_id = src.get("attachment_id") or data.get("attachment_id") or data.get("id")
                    title = (src.get("title") or data.get("filename") or data.get("title") or slug).strip()
                    if att_id:
                        with SessionLocal() as db:
                            att = db.get(Attachment, att_id)
                            if att:
                                text = (att.extracted_text or "").replace("\x00", "").strip()
                                stored = Path(att.stored_path) if att.stored_path else None
                                db.delete(att)
                                db.commit()
                                if stored and stored.exists():
                                    try:
                                        stored.unlink()
                                    except OSError:
                                        pass
                    if not text:
                        err = src.get("message") or "未读取到正文内容"
                else:
                    try:
                        err = r.json().get("detail") or f"HTTP {r.status_code}"
                    except Exception:
                        err = f"HTTP {r.status_code}"
            except Exception as e:
                err = f"{type(e).__name__}: {e}"

            if not err and text:
                consec_disconnect = 0
                fname = safe_filename(title, slug)
                fpath = SAVE_DIR / fname
                fpath.write_text(f"# {title}\n\n> 来源：{url}\n\n{text}\n", encoding="utf-8")
                rec = {
                    "ok": True, "slug": slug, "ns": t["ns"], "url": url,
                    "title": title, "file": str(fpath), "chars": len(text),
                    "latest_date": t["latest_date"], "stories": t["stories"],
                }
                res_kind = upsert_one(rec, text)
                if res_kind == "imported":
                    imported += 1
                with CKPT_PATH.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                ok_cnt += 1
            else:
                fail_cnt += 1
                failures.append({"url": url, "slug": slug, "ns": t["ns"], "error": err, "stories": [s["id"] for s in t["stories"]]})
                if "未连接" in err or "已断开" in err:
                    consec_disconnect += 1
                    if consec_disconnect >= 3:
                        print(f"连续 {consec_disconnect} 次提示语雀助手未连接，暂停批处理（可恢复续跑）。", flush=True)
                        break
                else:
                    consec_disconnect = 0

            if idx % 10 == 0 or idx == len(targets):
                print(f"  进度 {idx}/{len(targets)} · 成功 {ok_cnt} · 入库 {imported} · 失败 {fail_cnt}", flush=True)
            time.sleep(1.8)

    with SessionLocal() as db:
        record(db, "admin", "批量补录语雀关联文档", "Chrome语雀助手",
               f"成功 {ok_cnt} / 失败 {fail_cnt} · 入库新增 {imported}")
        db.commit()

    report = SAVE_DIR / "_result.json"
    report.write_text(json.dumps({
        "total": len(targets), "ok": ok_cnt, "failed": fail_cnt,
        "imported": imported, "failures": failures,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"YUQUE_DONE total={len(targets)} ok={ok_cnt} failed={fail_cnt} imported={imported}", flush=True)
    if failures:
        print("FAILURES_SAMPLE:", json.dumps(failures[:8], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
