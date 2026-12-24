#!/usr/bin/env python3
"""将本地语雀归档（6,298 篇 MD）与 2025/2026 禅道需求（2,897 条）幂等导入 KOne 当前数据库。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.ai_platform import pool
from app.db import Base, SessionLocal, engine, ensure_schema
from app.models import Library
from app.services import archive_knowledge as ak


def main() -> None:
    parser = argparse.ArgumentParser(description="导入本地语雀归档与 2025/2026 禅道需求到 KOne 数据库")
    parser.add_argument("--yuque-dir", default="/Users/admin/Desktop/yuque", help="本地语雀归档根目录")
    parser.add_argument(
        "--zentao-dir",
        default="/Users/admin/Desktop/yuque/禅道/需求",
        help="禅道导出 JSON 目录（包含 禅道需求_2025.json / 禅道需求_2026.json）",
    )
    parser.add_argument("--library-id", type=int, default=1, help="目标资料库 ID（默认 1）")
    parser.add_argument("--actor", default="admin", help="审计操作人")
    parser.add_argument("--skip-yuque", action="store_true", help="跳过语雀归档导入")
    parser.add_argument("--skip-zentao", action="store_true", help="跳过禅道需求导入")
    args = parser.parse_args()

    Base.metadata.create_all(engine)
    ensure_schema()

    zentao_dir = Path(args.zentao_dir)
    zentao_files = [p for p in (zentao_dir / "禅道需求_2025.json", zentao_dir / "禅道需求_2026.json") if p.exists()]

    with SessionLocal() as db:
        lib = db.get(Library, args.library_id)
        if not lib:
            lib = db.query(Library).order_by(Library.id).first()
            if not lib:
                lib = Library(name="测试组标准产品测试用例库")
                db.add(lib)
                db.commit()
            args.library_id = lib.id
        print(f"目标数据库：{engine.dialect.name} | 资料库：#{args.library_id} ({lib.name})")

        if not args.skip_zentao:
            all_records = []
            for jf in zentao_files:
                rows = json.loads(jf.read_text(encoding="utf-8"))
                print(f"读取禅道导出：{jf.name} ({len(rows)} 条)")
                all_records.extend(rows)
            if all_records:
                z_stats = pool.import_zentao_records(db, args.library_id, all_records, actor=args.actor)
                print("禅道需求入库结果：", json.dumps(z_stats, ensure_ascii=False))
            else:
                print("未找到禅道 JSON 文件，跳过。")

        if not args.skip_yuque:
            y_stats = ak.import_local_yuque(
                db,
                library_id=args.library_id,
                root_dir=Path(args.yuque_dir),
                zentao_json_paths=zentao_files,
                actor=args.actor,
            )
            print("语雀历史归档入库结果：", json.dumps(y_stats, ensure_ascii=False))


if __name__ == "__main__":
    main()
