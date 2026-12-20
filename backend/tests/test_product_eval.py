"""Synthetic retrieval checks only. Never load customer data or call a live model."""
from pathlib import Path

from test_core import client
from test_enterprise import offline, sync, library_space
from app.services import external_docs


def test_shared_retrieval(client, monkeypatch):
    rows = [line.split("\t") for line in (Path(__file__).parent / "evaluation/product.tsv").read_text().splitlines()]
    assert len(rows) == 30
    fixtures = {}
    monkeypatch.setattr(external_docs, "fetch_feishu", lambda url: fixtures[url])
    for i,(domain,title,rule) in enumerate(rows):
        url = f"https://demo.feishu.cn/docx/MockRule{i}"
        fixtures[url] = dict(title=title, text=title+"规则："+rule)
        doc = sync(client,[url],allow_product=True,domain=domain,knowledge_type="业务规则")
        assert doc.json()["items"][0]["result"] == "imported"
    space = library_space(client, client.get("/api/platform").json()["spaces"])
    for domain,title,rule in rows:
        body = dict(question=title+"有什么要求", space_id=space, domain=domain, knowledge_type="业务规则")
        reply = client.post("/api/platform/product",json=body).json()
        assert reply["mode"] == "extract"
        assert rule in reply["sources"][0]["text"], title
        qa = client.post("/api/enterprise/search",json=dict(query=body["question"],domain=domain,
                                                            knowledge_type="业务规则")).json()
        assert reply["sources"][0]["id"] == qa["items"][0]["id"]
