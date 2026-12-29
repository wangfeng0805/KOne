import io
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.config import require_test_database
from app.db import engine
from app.main import app
from app.services.importer import parse_steps


@pytest.fixture(scope="module")
def client():
    require_test_database(str(engine.url))
    with TestClient(app, client=("127.0.0.1", 50000)) as c:
        token = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["token"]
        c.headers["Authorization"] = f"Bearer {token}"
        yield c


def add_tester(db, user, *, download=False):
    """Explicit test fixture. Production users without profiles have no QA rights."""
    from app.models import Profile, TransferGrant
    db.add(user)
    db.flush()
    db.add(Profile(user_id=user.id, jobs=["QA"]))
    if download:
        db.add(TransferGrant(user_id=user.id, download=True))


def _xlsx(rows):
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_parse_steps_zentao_format():
    steps = parse_steps("1. 打开次卡页面\n2. 点击核销\n2.1 输入核销码\n3. 确认", "1. 页面正常加载\n2.1 校验通过\n3. 剩余次数减 1")
    assert [s["step"] for s in steps] == ["打开次卡页面", "点击核销", "输入核销码", "确认"]
    assert steps[2]["level"] == 1 and steps[2]["expected"] == "校验通过"
    assert steps[1]["expected"] == ""


def test_import_search_and_crud(client):
    lib_id = client.get("/api/libraries").json()[0]["id"]
    data = _xlsx([
        ["用例编号", "所属模块", "用例标题", "前置条件", "步骤", "预期", "优先级", "用例类型"],
        ["101", "/会员卡/次卡(#3)", "次卡核销-剩余次数为0时核销", "会员持有次卡", "1. 扫码核销\n2. 确认", "1. 提示次数不足\n2. 核销失败", "1", "功能测试"],
        ["102", "/会员卡/储值卡(#4)", "储值卡支付-余额不足", "余额 10 元", "1. 下单 20 元\n2. 选择储值卡支付", "1. 下单成功\n2. 提示余额不足", "2", "功能测试"],
        ["103", "/电子发票", "电子发票-开具红字发票", "", "1. 选择已开票订单\n2. 冲红", "2. 生成红字发票", "3", "功能测试"],
        ["", "/电子发票", "", "", "", "", "", ""],
    ])
    files = {"file": ("zentao.xlsx", data)}
    form = {"library_id": str(lib_id), "source": "zentao", "status": "active", "dry_run": "true"}
    preview = client.post("/api/imports/excel", data=form, files=files).json()
    assert preview["total"] == 4 and len(preview["errors"]) == 1 and len(preview["preview"]) == 3

    form["dry_run"] = "false"
    res = client.post("/api/imports/excel", data=form, files={"file": ("zentao.xlsx", data)}).json()
    assert res["created"] == 3
    again = client.post("/api/imports/excel", data=form, files={"file": ("zentao.xlsx", data)}).json()
    assert again["created"] == 0 and again["updated"] == 3  # 按禅道编号去重

    tree = client.get(f"/api/libraries/{lib_id}/modules").json()
    names = {n["name"]: n for n in tree}
    assert names["会员卡"]["count"] == 2
    assert {"次卡", "权益卡", "储值卡", "线下售卡"}.issubset({c["name"] for c in names["会员卡"]["children"]})

    meta = client.get("/api/meta").json()
    assert meta["case_types"] == ["单元测试", "接口测试", "功能测试", "安装部署", "配置相关", "性能测试", "安全相关", "其他"]
    assert meta["stages"] == ["单元测试阶段", "功能测试阶段", "集成测试阶段", "系统测试阶段", "冒烟测试阶段", "版本验证阶段"]

    # 1) 语义模糊检索：用自然语言同义表达（无“储值卡/余额不足”原词重叠：预付卡 钱不够结账）也能通过 Qdrant 向量命中
    sem_res = client.post("/api/search", json={
        "query": "预付卡里钱不够结账怎么提示", "mode": "fuzzy", "filters": {"library_id": lib_id},
    }).json()
    assert sem_res["semantic"] is True and "qdrant" in sem_res["index"]["vector_store"]
    sem_hits = sem_res["items"]
    assert sem_hits and sem_hits[0]["title"] == "储值卡支付-余额不足"
    assert "semantic" in sem_hits[0]["hits"] and (sem_hits[0]["similarity"] or 0) > 0.5
    assert sem_hits[0]["snippet"]

    # 2) 精确匹配检索：多个空格词必须全部精确出现
    ex_hits = client.post("/api/search", json={
        "query": "储值卡 20 元", "mode": "exact", "filters": {"library_id": lib_id},
    }).json()["items"]
    assert len(ex_hits) == 1 and ex_hits[0]["title"] == "储值卡支付-余额不足"
    ex_none = client.post("/api/search", json={
        "query": "预付卡 钱不够", "mode": "exact", "filters": {"library_id": lib_id},
    }).json()["items"]
    assert ex_none == []

    hits = client.post("/api/search", json={"query": "储值卡 余额不足", "filters": {"library_id": lib_id}}).json()["items"]
    assert hits and hits[0]["title"] == "储值卡支付-余额不足"

    member_id = names["会员卡"]["id"]
    scoped = client.post("/api/search", json={"query": "发票", "filters": {"library_id": lib_id, "module_id": member_id}}).json()
    assert scoped["items"] == []

    case_id = hits[0]["id"]
    by_id = client.post("/api/search", json={"query": f"#{case_id}", "filters": {"library_id": lib_id}}).json()["items"]
    assert by_id[0]["id"] == case_id

    case = client.get(f"/api/cases/{case_id}").json()
    assert case["product"] == "会员卡" and case["module_name"] == "储值卡"
    case["priority"] = 1
    body = {k: v for k, v in case.items() if k not in ("id", "attachments", "module_path", "created_at", "updated_at",
                                                       "owner", "reviewer", "revision", "zentao_id", "source")}
    assert client.put(f"/api/cases/{case_id}", json={**body, "note": "调高优先级"}).json()["revision"] == 2  # 重复导入内容未变，不产生新版本
    hist = client.get(f"/api/cases/{case_id}/history").json()
    assert hist[0]["note"] == "调高优先级"

    sim = client.post("/api/cases/similar", json={"library_id": lib_id, "title": "储值卡支付余额不足"}).json()
    assert sim and sim[0]["id"] == case_id

    export = client.get(f"/api/cases/export?library_id={lib_id}")
    assert export.status_code == 200 and len(export.content) > 1000

    client.delete(f"/api/cases/{case_id}")
    hits = client.post("/api/search", json={"query": "储值卡 余额不足", "filters": {"library_id": lib_id}}).json()["items"]
    assert case_id not in [h["id"] for h in hits]


def test_zentao_leaf_module_and_html_cleanup(client):
    lib_id = client.get("/api/libraries").json()[0]["id"]
    data = _xlsx([
        ["用例编号", "所属模块", "用例名称", "前置条件", "步骤", "预期", "优先级", "用例类型", "适用阶段", "用例状态", "由谁创建"],
        ["3001", "消息推送基础设置(#1011)", "点击&#039;确认&#039;保存", "条件1<br />\n条件2",
         "1. 选择&#039;易信&#039;\n1.1. 填写密钥", "1. \n1.1. 保存成功", "1", "配置相关", "\n单元测试阶段", "研究中", "张礼俊"],
        ["3002", "选座(#415)", "选座打票测试", "", "1. 正常打票", "1. 出票成功", "2", "功能测试", "冒烟测试阶段", "正常", "xuejia"],
        ["3003", "选座(#415)", "选座打票测试", "不同前置但同名用例", "1. 快捷打票", "1. 出票成功", "2", "功能测试", "冒烟测试阶段", "正常", "xuejia"],
    ])
    res = client.post("/api/imports/excel",
                      data={"library_id": str(lib_id), "source": "zentao", "status": "active", "dry_run": "false"},
                      files={"file": ("z.xlsx", data)}).json()
    assert res["created"] == 3 and res["updated"] == 0
    c1 = client.get("/api/cases/3001").json()
    assert c1["module_path"] == "/企业管理员系统/基础设置/消息推送基础设置"
    assert c1["title"] == "点击'确认'保存"
    assert c1["precondition"] == "条件1\n条件2"
    assert c1["case_type"] == "配置相关" and c1["stage"] == "单元测试阶段"
    assert c1["status"] == "investigate" and c1["owner"] == "张礼俊"
    assert c1["steps"][1]["level"] == 1 and c1["steps"][1]["expected"] == "保存成功"

    c2 = client.get("/api/cases/3002").json()
    assert c2["module_path"] == "/选座票务系统/选座票务"


def _call(cid, name, args):
    return SimpleNamespace(id=cid, function=SimpleNamespace(name=name, arguments=json.dumps(args, ensure_ascii=False)))


class FakeLLM:
    """检索和已确认的生成分别在两个受限阶段执行。"""

    def __init__(self):
        self.turns = [
            [_call("c1", "search_cases", {"query": "次卡 核销"})],
            [_call("first", "final_answer", {"answer": "已检索。", "card_intent":"none"})],
            [_call("c2", "propose_cases", {"basis": "参考 #1", "cases": [
                {"title": "次卡转赠-转赠后原持有人核销", "module_path": "会员卡/次卡", "priority": 1,
                 "steps": [{"step": "A 转赠次卡给 B", "expected": "转赠成功"},
                           {"step": "A 使用该卡核销", "expected": "提示卡已转赠，核销失败"}]}]})],
            [_call("c3", "final_answer", {"answer": "已生成 1 条用例草稿。", "card_intent": "case_drafts"})],
        ]
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        calls = self.turns.pop(0)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="", tool_calls=calls))])


def agent_events(message, session_id, library_id=1, **payload):
    # Exercise the model tools directly. The public chat route is strictly Q&A.
    from app.agent.loop import run_chat
    from app.db import SessionLocal
    with SessionLocal() as db:
        return list(run_chat(db, "admin", message, session_id, library_id, None, **payload))


def test_agent_generates_drafts_and_accept(client, monkeypatch):
    from app.agent import loop
    fake = FakeLLM()
    monkeypatch.setattr(loop, "chat_client", lambda: fake)
    lib_id = client.get("/api/libraries").json()[0]["id"]
    from test_jobs import story_fixture
    events = agent_events("查询次卡核销用例", "gift-query", lib_id)
    assert any(e.get("label") == "检索历史用例" for e in events)
    events = agent_events("次卡支持转赠，生成用例", "gift", lib_id, card_action={"type":"confirm_generation"})
    labels = [e["label"] for e in events if e["type"] == "step"]
    assert "批量生成用例草稿" in labels
    assert "".join(e["text"] for e in events if e["type"] == "token") == "已生成 1 条用例草稿。"
    cards = [e["card"] for e in events if e["type"] == "card"]
    assert cards[0]["type"] == "case_drafts" and cards[0]["items"][0]["title"].startswith("次卡转赠")
    jid = story_fixture("次卡支持转赠", lib_id, cards[0]["items"])
    created = client.post("/api/drafts/accept", json={"job_id": jid, "library_id": lib_id, "drafts": cards[0]["items"]}).json()["created"]
    case = client.get(f"/api/cases/{created[0]}").json()
    assert case["source"] == "ai" and case["module_path"] == "/会员卡/次卡" and len(case["steps"]) == 2


def test_prd_upload_decision_card_and_batch_generation(client, monkeypatch):
    from docx import Document
    from app.agent import loop

    # 构造一份带标题和字段规则表格的 Word PRD
    doc = Document()
    doc.add_heading("次卡续卡功能 PRD (CR-2026-88 / v2.5)", level=1)
    doc.add_paragraph("会员在次卡到期前 N 天内可在小程序发起续卡支付。")
    tbl = doc.add_table(rows=2, cols=2)
    tbl.rows[0].cells[0].text, tbl.rows[0].cells[1].text = "字段", "规则"
    tbl.rows[1].cells[0].text, tbl.rows[1].cells[1].text = "提前续卡天数", "正整数 1-90，必填"
    buf = io.BytesIO()
    doc.save(buf)

    up = client.post("/api/attachments", data={"kind": "prd"},
                     files={"file": ("次卡续卡PRD.docx", buf.getvalue(),
                                     "application/vnd.openxmlformats-officedocument.wordprocessingml.document")}).json()
    assert up["kind"] == "prd" and up["text_length"] > 30 and "提前续卡天数" in up["preview"]

    # 第一轮：上传 PRD → 模型调用 ask_user_decision 弹出交互确认卡
    class Phase1LLM:
        def __init__(self):
            self.turns = [
                [_call("d1", "ask_user_decision", {
                    "title": "生成前确认：归属菜单与待定规则",
                    "show_hierarchy": True,
                    "product": "会员卡", "module_name": "次卡", "menu_l1": "续卡设置", "menu_l2": "续卡规则",
                    "version": "v2.5", "requirement_ids": "CR-2026-88",
                    "scope_options": ["后台续卡天数配置", "小程序续卡支付"],
                    "questions": [{"id": "q1", "question": "续卡后有效期起算点？", "options": ["原到期日顺延", "支付当日起算"]}],
                })],
                [_call("d2", "final_answer", {"answer": "请确认生成范围与归属菜单。", "card_intent": "decision_card"})],
            ]
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

        def _create(self, **kw):
            sys_msg = kw["messages"][0]["content"]
            assert "次卡续卡PRD.docx" not in sys_msg
            docs = json.loads(kw["messages"][1]["content"])["documents"]
            assert "次卡续卡PRD.docx" in docs and "提前续卡天数" in docs
            calls = self.turns.pop(0)
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="", tool_calls=calls))])

    monkeypatch.setattr(loop, "chat_client", lambda: Phase1LLM())
    evs1 = agent_events("", "prd-s1", attachment_ids=[up["id"]], card_action={"type":"analyze"})
    dcards = [e["card"] for e in evs1 if e["type"] == "card"]
    assert dcards and dcards[0]["type"] == "decision_card"
    assert dcards[0]["meta"]["prd_doc"] == "次卡续卡PRD.docx"
    assert dcards[0]["hierarchy"]["menu_l1"] == "续卡设置"

    # 第二轮：用户在卡片确认 → card_action 触发批量生成草稿并继承全部 10 项元数据
    class Phase2LLM:
        def __init__(self):
            self.turns = [
                [_call("g1", "propose_cases", {"basis": "次卡续卡PRD.docx", "cases": [
                    {"title": "次卡续卡-提前续卡天数输入边界校验(1-90)", "precondition": "进入次卡配置页",
                     "priority": 1, "keywords": "续卡,边界值",
                     "steps": [{"step": "输入 0 和 91 保存", "expected": "拦截并提示请输入 1-90 的正整数"}]}]})],
                [_call("g2", "final_answer", {"answer": "已按确认配置批量生成用例草稿。", "card_intent": "case_drafts"})],
            ]
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

        def _create(self, **kw):
            # 已确认状态下不再向模型暴露 ask_user_decision
            tool_names = [t["function"]["name"] for t in kw["tools"]]
            assert "ask_user_decision" not in tool_names
            calls = self.turns.pop(0)
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="", tool_calls=calls))])

    monkeypatch.setattr(loop, "chat_client", lambda: Phase2LLM())
    evs2 = agent_events("", "prd-s1", attachment_ids=[up["id"]], card_action={
            "type": "confirm_generation",
            "hierarchy": dcards[0]["hierarchy"],
            "meta": dcards[0]["meta"],
            "selected_scopes": ["后台续卡天数配置"],
            "answers": [{"id": "q1", "question": "续卡后有效期起算点？", "answer": "原到期日顺延"}],
            "attachment_ids": [up["id"]],
        })
    gcards = [e["card"] for e in evs2 if e["type"] == "card"]
    assert gcards and gcards[0]["type"] == "case_drafts"
    draft = gcards[0]["items"][0]
    assert draft["product"] == "会员卡" and draft["menu_l2"] == "续卡规则"
    assert draft["version"] == "v2.5" and draft["requirement_ids"] == "CR-2026-88"

    from test_jobs import story_fixture
    jid = story_fixture("次卡续卡", drafts=gcards[0]["items"])
    accepted = client.post("/api/drafts/accept", json={"job_id": jid,
        "drafts": gcards[0]["items"], "attachment_ids": [up["id"]],
    }).json()["created"]
    saved = client.get(f"/api/cases/{accepted[0]}").json()
    assert saved["module_path"] == "/会员卡/次卡/续卡设置/续卡规则"
    assert saved["product"] == "会员卡" and saved["menu_l1"] == "续卡设置" and saved["menu_l2"] == "续卡规则"
    assert saved["prd_doc"] == "次卡续卡PRD.docx" and saved["version"] == "v2.5"
    assert any(a["filename"] == "次卡续卡PRD.docx" for a in saved["attachments"])


def test_agent_without_model_falls_back_to_search(client):

    lib_id = client.get("/api/libraries").json()[0]["id"]
    with client.stream("POST", "/api/chat/stream", json={"message": "电子发票 红字", "library_id": lib_id}) as r:
        events = [json.loads(line[5:]) for line in r.iter_lines() if line.startswith("data:")]
    cards = [e["card"] for e in events if e["type"] == "card"]
    assert cards and cards[0]["type"] == "case_list"


# ---------------------------------------------------------------- 禅道 / 语雀 / 飞书 / Figma 集成
def _fake_external():
    import httpx

    story = {
        "id": "4853", "title": "图片上传改造", "status": "active", "stage": "developing", "pri": "3",
        "category": "feature",
        "spec": '<p><a href="https://www.yuque.com/gebiao/vemcnq/po4mggy5n47z4ilm">'
                'https://www.yuque.com/gebiao/vemcnq/po4mggy5n47z4ilm</a></p>'
                '<p>设计稿：https://www.figma.com/design/AbC123/上传?node-id=1-2</p>'
                '<p>参考：https://example.com/other</p>',
        "verify": "", "files": {},
        "tasks": {"2": [{"id": "12340", "name": "【后端】图片上传改造", "type": "devel", "status": "doing",
                         "assignedTo": "jiaoliang"},
                        {"id": "12268", "name": "【前端 B】图片上传改造", "type": "devel", "status": "wait",
                         "assignedTo": "lili"}]},
    }
    task = {"id": "12340", "name": "【后端】图片上传改造", "type": "devel", "status": "doing", "assignedTo": "jiaoliang",
            "desc": "<p>接口 POST /api/upload，单张不超过 10MB，仅支持 jpg/png。</p>"
                    "<p>设计文档：https://xxx.feishu.cn/docx/DocToken123</p>", "files": {}}

    def wrap(d):
        return httpx.Response(200, json={"status": "success", "data": json.dumps(d, ensure_ascii=False)})

    def handler(req: httpx.Request):
        u = str(req.url)
        if u.endswith("api-getSessionID.json"):
            return wrap({"sessionName": "zentaosid", "sessionID": "abc"})
        if "user-login.json" in u:
            return httpx.Response(200, json={"status": "success", "user": {"account": "qa"}})
        if "story-view-4853.json" in u:
            return wrap({"story": story, "product": {"name": "【标准产品】AnTank基础系统"}, "modulePath": []})
        if "task-view-12340.json" in u:
            return wrap({"task": task})
        if "/api/v2/repos/gebiao/vemcnq/docs/po4mggy5n47z4ilm" in u:
            assert req.headers["X-Auth-Token"] == "yq-token"
            return httpx.Response(200, json={"data": {"title": "图片上传改造 PRD",
                                                      "body": "# 图片上传改造\n支持批量上传 9 张图片，单张 ≤10MB。"}})
        if "api.figma.com" in u:
            return httpx.Response(403, json={"err": "Invalid token"})
        if "tenant_access_token" in u:
            return httpx.Response(200, json={"code": 0, "tenant_access_token": "t-1"})
        if "/docx/v1/documents/DocToken123/raw_content" in u:
            return httpx.Response(200, json={"code": 0, "data": {"content": "上传接口设计：返回码 40013 表示格式不支持。"}})
        if "/docx/v1/documents/DocToken123" in u:
            return httpx.Response(200, json={"code": 0, "data": {"document": {"title": "图片上传技术方案"}}})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_zentao_story_tasks_and_references(client, monkeypatch):
    from app.agent import loop
    from app.config import settings
    from app.services import external_docs, zentao

    monkeypatch.setattr(external_docs, "_transport", _fake_external())
    monkeypatch.setattr(settings, "ZENTAO_BASE_URL", "https://lengliwh.chandao.net/")
    for k, v in {"ZENTAO_ACCOUNT": "qa", "ZENTAO_PASSWORD": "pwd", "YUQUE_TOKEN": "yq-token",
                 "FEISHU_APP_ID": "cli", "FEISHU_APP_SECRET": "sec", "FIGMA_TOKEN": "bad"}.items():
        monkeypatch.setattr(settings, k, v)

    info = zentao.parse_story_url("https://lengliwh.chandao.net/execution-storyView-4853-2.html")
    assert info == {"base_url": "https://lengliwh.chandao.net/", "story_id": 4853, "execution_id": 2,
                    "url": "https://lengliwh.chandao.net/execution-storyView-4853-2.html"}

    r = client.post("/api/zentao/story", json={"url": info["url"]}).json()
    assert r["story"]["title"] == "图片上传改造" and r["story"]["product"].endswith("AnTank基础系统")
    assert [t["id"] for t in r["tasks"]] == [12340, 12268] and r["tasks"][0]["type"] == "开发"
    by_type = {s["source_type"]: s for s in r["sources"]}
    assert by_type["yuque"]["status"] == "ok" and by_type["yuque"]["title"] == "图片上传改造 PRD"
    assert by_type["figma"]["status"] == "failed" and "Figma" in by_type["figma"]["message"]
    assert by_type["other"]["status"] == "skipped"
    assert r["meta"]["requirement_ids"] == "#4853" and "yuque.com" in r["meta"]["prd_doc"]
    assert len(r["attachment_ids"]) == 2  # 需求正文 + 语雀文档

    t = client.post("/api/zentao/tasks", json={"base_url": r["base_url"], "story_id": 4853,
                                               "task_ids": [12340]}).json()
    t_types = {s["source_type"]: s for s in t["sources"]}
    assert t_types["zentao_task"]["status"] == "ok" and t_types["feishu"]["title"] == "图片上传技术方案"
    assert "feishu.cn" in t["meta"]["design_doc"]

    all_ids = r["attachment_ids"] + t["attachment_ids"]

    class LLM:
        def __init__(self):
            self.turns = [
                [_call("p1", "propose_cases", {"basis": "禅道需求 #4853", "cases": [
                    {"title": "图片上传-格式不支持返回40013", "priority": 2,
                     "steps": [{"step": "上传 gif 图片", "expected": "提示仅支持 jpg/png"}]}]})],
                [_call("p2", "final_answer", {"answer": "已生成。", "card_intent": "case_drafts"})],
            ]
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

        def _create(self, **kw):
            sys_msg = kw["messages"][0]["content"]
            assert "批量上传 9 张图片" not in sys_msg
            docs = json.loads(kw["messages"][1]["content"])["documents"]
            assert "批量上传 9 张图片" in docs and "40013" in docs and "单张不超过 10MB" in docs
            calls = self.turns.pop(0)
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="", tool_calls=calls))])

    monkeypatch.setattr(loop, "chat_client", lambda: LLM())
    evs = agent_events("直接生成", "zt-1", attachment_ids=all_ids, card_action={"type":"confirm_generation"})
    cards = {e["card"]["type"]: e["card"] for e in evs if e["type"] == "card"}
    refs = cards["references"]["items"]
    assert [x["source_type"] for x in refs] == ["zentao_story", "zentao_task", "yuque", "feishu"]
    assert refs[0]["url"].endswith("execution-storyView-4853-2.html")


@pytest.mark.parametrize("origin,suffix", [
    ("http://10.0.0.2:8000", "-1.3"),
    ("https://qa.internal.example", ""),
])
def test_reader_download_is_bound_to_workbench(origin, suffix):
    from zipfile import ZipFile

    response = TestClient(app, base_url=origin).get(
        f"/static/kasiqa-yuque-extension{suffix}.zip?origin=https://untrusted.invalid")
    assert response.status_code == 200
    with ZipFile(io.BytesIO(response.content)) as archive:
        assert json.loads(archive.read("chrome-yuque/workbench.json")) == {"origin": origin}
        manifest = json.loads(archive.read("chrome-yuque/manifest.json"))
        assert manifest["version"] == "1.5.1"
        assert not {"downloads","webRequest"} & set(manifest["permissions"] + manifest.get("optional_permissions", []))
        assert "tabs" not in manifest["permissions"]
        assert not any(origin in p for p in manifest["host_permissions"])
    assert "no-store" in response.headers["cache-control"]


def test_reader_download_rejects_unsafe_host():
    response = TestClient(app).get("/static/kasiqa-yuque-extension.zip",
                                   headers={"host": "wrong@untrusted.invalid"})
    assert response.status_code == 400
