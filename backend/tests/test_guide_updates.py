"""User guide contract. Make navigation, offline help and no-model answers agree."""
from app.services import operation_guide as guide
from app.ai_platform import model_settings
from test_core import client


def test_read_and_search_new_topics_without_inference(client,monkeypatch):
    from app.ai_platform import gateway
    def no_call(*args, **kwargs):
        raise AssertionError("Unambiguous operation questions should use the manual")
    monkeypatch.setattr(gateway,"complete",no_call)
    downloaded=client.get("/api/guide/manual.md").text
    for question, key in [
        ("如何修改 DeepSeek API Key？","credentials"),
        ("怎么给测试点提取切换模型？","scene_models"),
        ("为什么本地模型费用是零？","costs"),
        ("成本统计怎么看？","ai_usage"),
        ("切换模型需要重启吗？","modes"),
        ("如何跟随平台设置？","modes"),
        ("什么是数字人管理？","queue"),
        ("空闲资源怎么回收？","schedule"),
        ("按创建人和更新日期筛选用例","case_search"),
        ("如何恢复隐藏列","columns"),
        ("分栏怎么恢复默认宽度","layout"),
        ("给用例步骤添加附件","case_steps"),
        ("批量修改怎么回退","undo"),
        ("如何批量移动用例","case_move"),
        ("如何导出客户模板","client_excel"),
        ("本次暂缓和仅完整测试有什么区别？","impact"),
        ("小卡为什么保留原稿？","review"),
        ("提意见时怎么关联分析任务？","feedback"),
        ("语雀文档同步失败怎么办？","doc_access"),
        ("怎么填写多个 PRD 文档？","references"),
        ("如何判断相似用例是否重复？","duplicates"),
        ("小卡悬浮图标怎么移动？","layout"),
        ("能自动执行用例吗？","execution_center"),
    ]:
        assert guide.search(question,"start")[0]["id"] == key
        reply=client.post("/api/guide/ask",data={"question":question})
        assert reply.status_code == 200
        data=reply.json()
        assert data["route"]=="manual" and data["sources"][0]["id"]==key, (question, data)
        assert data["sources"][0]["title"] in downloaded
    for label in model_settings.SCENES.values():
        assert label in downloaded, label


def test_guide_links_and_screenshot_context():
    import json
    from app.config import settings
    from app.api.guide import _INSTRUCTIONS, _guide_context
    assert set(guide.BY_ID)==set(guide._TOPICS)
    assert all(a['id'] not in a['related'] and all(k in guide.BY_ID for k in a["related"])
               for a in guide.ARTICLES)
    assert len(guide.BY_ID) == len(guide.ARTICLES)
    assert all(len(set(a["related"])) == len(a["related"]) for a in guide.ARTICLES)
    # Leave room for the maximum normal question, the screenshot and response.
    question = "文" * 2000
    hits = guide.search(question, "credentials")
    text, sections = _guide_context(hits, "credentials", question, True)
    assert sections.keys() == guide.BY_ID.keys()
    assert len(text) + len(_INSTRUCTIONS) + 4096 + 1200 + 640 <= settings.LOCAL_CHAT_CONTEXT
    chapters = json.loads(text)["manual"]
    assert chapters == sections
    assert all(step in chapters["credentials"] for step in guide.BY_ID["credentials"]["steps"])
