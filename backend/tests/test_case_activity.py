from datetime import datetime
from io import BytesIO

import numpy as np
from openpyxl import load_workbook
import pytest

from test_core import client


@pytest.fixture
def records(client, monkeypatch):
    from app.db import SessionLocal
    from app.models import CaseHistory
    from app.services import cases, llm

    # All four titles share the same keywords. Exercise actual vector filtering
    # with identical scores rather than relying on the corpus's BM25 term weights.
    monkeypatch.setattr(llm, "embed", lambda texts, **kw: np.ones((len(texts), 512), dtype=np.float32))
    monkeypatch.setattr(llm, "embedding_enabled", lambda: True)
    ids = []
    with SessionLocal() as db:
        for i, (author, editor) in enumerate([("甲方作者", "乙方编辑"), ("甲方作者", "丙方编辑"),
                                              ("丁方作者", "乙方编辑"), ("甲方作者", "乙方编辑")]):
            row = cases.create_case(db, dict(title="审计四项联动验证" + str(i), library_id=1),
                                    author, source="import", changed_by="导入员")
            row.created_at = datetime(2026, 11, 9 if i == 2 else 10, 0, 0)
            cases.update_case(db, row, {"priority": 1}, editor)
            db.flush()
            h = db.query(CaseHistory).filter_by(case_id=row.id, revision=row.revision).one()
            h.changed_at = datetime(2026, 11, 12, 0) if i == 3 else datetime(2026, 11, 11, 23, 59, 59, 999999)
            # Indexing can update the storage timestamp without changing a revision.
            row.updated_at = datetime(2026, 12, 19)
            ids.append(row.id)
        db.commit()
        cases.sync_index(db, ids, embed_async=False)
    return ids


def test_activity_in_list_search_and_exports(client, records):
    options = client.get("/api/libraries/1/scope").json()
    assert "甲方作者" in options["creators"] and "乙方编辑" in options["updaters"]
    filters = dict(created_from="2026-11-10", created_to="2026-11-10", updated_from="2026-11-11",
                   updated_to="2026-11-11", created_by="甲方作者", updated_by="乙方编辑")
    data = client.get("/api/cases", params={**filters, "size":1}).json()
    assert data["total"] == 1 and data["items"][0]["id"] == records[0]
    detail = client.get(f"/api/cases/{records[0]}").json()
    for row in [data["items"][0], detail]:
        assert row["created_at"].startswith("2026-11-10T00:00")
        assert row["updated_at"].startswith("2026-11-11T23:59:59")
        assert row["created_by"] == row["owner"] == "甲方作者"
        assert row["updated_by"] == "乙方编辑"

    def exported(response):
        sheet = load_workbook(BytesIO(response.content), read_only=True).active
        return [row[0] for row in sheet.iter_rows(min_row=2, values_only=True)]

    assert exported(client.get("/api/cases/export", params=filters)) == records[:1]
    for mode in ("exact", "advanced", "fuzzy"):
        body = dict(mode=mode, filters=filters, top_k=1, query="审计四项联动验证")
        if mode == "advanced":
            body["rules"] = [dict(field="title", op="contains", value=body.pop("query"))]
        data = client.post("/api/search", json=body).json()
        assert data["total"] == 1 and data["items"][0]["id"] == records[0]
        assert data["items"][0]["updated_by"] == "乙方编辑"
        if mode != "fuzzy":
            assert exported(client.post("/api/search/export", json=body)) == records[:1]
    results = client.post("/api/search", json=dict(mode="fuzzy", query="#" + str(records[1]),
                                                   filters=filters)).json()["items"]
    assert {row["id"] for row in results} <= {records[0]}
    assert client.get("/api/cases", params={"created_by":"甲方作者", "updated_to":"2026-11-11"}).json()["total"] == 2
    assert client.get("/api/cases", params={"updated_by":"乙方编辑", "updated_from":"2026-11-12"}).json()["total"] == 1


def test_reversed_and_invalid_date_ranges(client):
    for filters in [dict(created_from="2026-11-12", created_to="2026-11-11"),
                    dict(updated_from="2026-02-30")]:
        assert client.get("/api/cases", params=filters).status_code == 422
        assert client.post("/api/search", json={"query":"日期", "filters":filters}).status_code == 422
