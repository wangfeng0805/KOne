from io import BytesIO
import json

import pytest
from PIL import Image

from app.services import ollama, operation_guide as guide
from app.config import settings
from test_core import client


def screenshot():
    buf = BytesIO()
    Image.new("RGB", (90, 55), "white").save(buf, "PNG")
    return {"image": ("screen.png", buf.getvalue(), "image/png")}


def test_manual(client):
    assert client.get("/api/guide", headers={"Authorization": ""}).status_code == 401
    articles = client.get("/api/guide").json()["articles"]
    ids = {a["id"] for a in articles}
    assert len(ids) == len(articles) >= 20
    assert {key for a in articles for key in a["related"]} == ids
    assert len({a["title"] for a in articles}) == len(articles)
    assert all(a["steps"] and a["tips"] and set(a["related"]) <= ids for a in articles)
    md = client.get("/api/guide/manual.md")
    assert md.status_code == 200 and "attachment" in md.headers["content-disposition"]
    assert all(a["title"] in md.text for a in articles)
    assert "虚拟数字员工" in md.text and "测试点覆盖矩阵" in md.text
    assert "本人工作 → 测试 → 待处理任务" in md.text
    assert "数字人管理 → 测试 → 我的待办" in md.text
    assert "「系统操作指引」右侧的「提意见」" in md.text
    assert "下载手册" not in md.text


def test_validation(client):
    ask = "/api/guide/ask"
    assert client.post(ask, data={"question":" "}).status_code == 422
    assert client.post(ask, data={"question":"x","article_id":"missing"}).status_code == 422
    assert client.post(ask, files={"image":("x.png",b"bad","image/png")}).status_code == 422
    assert client.post(ask, files={"image":("x.png",b"0"*(5*1024**2+1),"image/png")}).status_code == 413
    assert client.post(ask, data={"question":"x"*2001}).status_code == 422


def test_guide_uses_local_model_and_filters_sources(client, monkeypatch):
    payloads = []
    def reply(payload):
        payloads.append(payload)
        return {"message":{"content":json.dumps({"answer":"按测试点查看关联用例","sources":["matrix","bad","matrix"]})}}
    monkeypatch.setattr(ollama, "_send", reply)
    monkeypatch.setattr(settings, "LOCAL_CHAT_MODEL", "test-local")
    monkeypatch.setattr(settings, "LOCAL_CHAT_CONTEXT", 32768)
    for mode, data, files in [("local",{"question":"为什么我的测试点覆盖矩阵导出时报错 E509？"},None),
                              ("hybrid",{"article_id":"matrix"},screenshot()),
                              ("local",{"question":"图中提示" * 500,"article_id":"work_counts"},screenshot()),
                              ("local",{"question":"如何理解这个比例？","article_id":"matrix"},screenshot())]:
        res = client.post("/api/guide/ask", data=data, files=files, headers={"X-AI-Mode":mode})
        assert res.status_code == 200
        item = res.json()
        assert item["route"] == "model" and not item["fallback"] and item["model"] == "test-local" and "关联用例" in item["answer"]
        assert [a["id"] for a in item["sources"]] == ["matrix"]
        assert "测试点覆盖矩阵" in str(payloads[-1]["messages"])
        assert bool(payloads[-1]["messages"][-1].get("images")) == bool(files)
        assert "tools" not in payloads[-1]


def test_guide_fallback_private(client,monkeypatch):
    from app.services import llm
    def blocked():
        raise AssertionError("must not request cloud")
    monkeypatch.setattr(llm,"vision_client",blocked)
    monkeypatch.setattr(llm,"chat_client",blocked)
    monkeypatch.setattr(settings, "LOCAL_CHAT_MODEL", "")
    res = client.post("/api/guide/ask", data={"question":"测试点覆盖矩阵"},files=screenshot()).json()
    assert res["route"] == "fallback" and res["fallback"] and res["sources"][0]["id"] == "matrix"
    assert "未能分析图片" in res["answer"]


def test_manual_intents():
    from app.services.operation_guide import search
    for q, key in [("如何委派禅道需求？","delegate"), ("什么是测试点","point"), ("虚拟数字员工","worker"),
                   ("测试点覆盖矩阵","matrix"), ("确认按钮是灰色的","disabled"), ("保存并重新分配","match")]:
        assert search(q,"start")[0]["id"] == key


def test_cloud_vision_requires_cloud_selection(client, monkeypatch):
    from types import SimpleNamespace as NS
    from app.services import llm
    requests = []
    def create(**kw):
        requests.append(kw)
        message = NS(content=json.dumps({"answer":"核对页面顶部提示","sources":["disabled"]}))
        return NS(choices=[NS(message=message)])
    def unavailable(*args,**kwargs):
        raise ollama.LocalModelError("offline")
    monkeypatch.setattr(ollama,"complete",unavailable)
    monkeypatch.setattr(llm,"vision_client", lambda: NS(chat=NS(completions=NS(create=create))))
    for mode in ("local","hybrid","cloud"):
        reply = client.post("/api/guide/ask", files=screenshot(), headers={"X-AI-Mode":mode})
        assert reply.status_code == 200 and "no-store" in reply.headers["cache-control"]
        assert reply.json()["fallback"] == (mode != "cloud")
        assert len(requests) == int(mode == "cloud")
    assert requests[0]["model"] == settings.VISION_MODEL
    assert requests[0]["messages"][-1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_confident_questions_skip_clients_and_model_queue(client, monkeypatch):
    from app.ai_platform import gateway
    from app.services import llm

    calls = []
    def unexpected(*args, **kwargs):
        calls.append(True)
        raise AssertionError("manual answers must not start a model call or trace")

    for obj, name in [(llm, "chat_client"), (llm, "vision_client"), (gateway, "track"),
                      (gateway, "complete"), (ollama, "_send")]:
        monkeypatch.setattr(obj, name, unexpected)

    queries = [
        ("请问，虚拟数字员工是什么意思？", "worker"),
        ("测试点和测试用例有什么区别", "point"),
        ("什么是测试点覆盖矩阵？", "matrix"),
        ("怎么查看测试点覆盖矩阵？", "matrix"),
        ("覆盖率怎么算？", "ratio"),
        ("如何委派禅道需求？", "delegate"),
        ("为什么无法确认测试点？", "disabled"),
        ("待确认是 0，为什么确认按钮是灰色？", "disabled"),
        ("待确认0为什么确认测试点（20）还是灰色的？", "disabled"),
        ("怎么添加助手", "tabs"),
        ("怎么添加数字员工", "capacity"),
        ("账号并发那里的待回收是什么意思？", "capacity"),
        ("怎么把待办转派给其他小卡？", "transfer"),
        ("怎么在操作指引里粘贴截图提问？", "guide"),
        ("在哪里提意见？", "admin"),
        ("如何切换 AI 模型？", "modes"),
        ("如何修改 DeepSeek API Key？", "credentials"),
        ("怎么给测试点提取切换模型？", "scene_models"),
        ("为什么本地模型费用是零？", "costs"),
        ("怎么填写多个 PRD 文档？", "references"),
        ("如何判断相似用例是否重复？", "duplicates"),
        ("平台管理里的模型配置在哪里？", "modes"),
        ("为什么看不到混合模式？", "modes"),
        ("如何按禅道 ID 查找历史任务？", "history"),
        ("正式覆盖是否代表测试通过？", "ratio"),
        ("保存并重新分配是什么意思？", "match"),
        ("如何切换到本地模式？", "modes"),
        ("如何导入 Excel 用例", "library"),
        ("本人工作和数字人管理有什么区别？", "queue"),
        ("为什么同一个需求有多个对话？", "history"),
        ("用户需求和研发需求有什么区别？", "handoff"),
        ("Story 和 Task 有什么区别？", "sources"),
        ("可以只上传 PRD 生成用例吗？", "sources"),
        ("怎么补充 UI 截图？", "files"),
        ("语雀助手未连接怎么办？", "yuque"),
        ("如何跳过失败项？", "cloud_retry"),
        ("生成用例失败会自动重试几次？", "cloud_retry"),
        ("管理员怎么查看系统运行日志？", "runtime"),
        ("怎么查询慢请求？", "runtime"),
        ("怎么查看追踪明细？", "trace"),
        ("辅助设计会读取公司代码吗？", "assist"),
        ("怎么分析变更影响？", "impact"),
        ("怎么撤销预选？", "risk"),
        ("产品问答搜不到资料怎么办？", "product"),
        ("怎么给对话结果打分？", "rating"),
        ("低分时怎么填写评价内容？", "rating"),
        ("怎么给对话评价上传图片？", "rating"),
        ("AI 执行追踪怎么查看评价截图？", "rating"),
        ("AI 执行追踪在哪里查看评价内容？", "rating"),
        ("如何清空评分？", "rating"),
        ("AI 执行追踪怎么按分数段查询？", "rating"),
        ("怎么筛选未评分的对话？", "rating"),
        ("提意见怎么关联分析任务？", "feedback"),
        ("如何查看我的意见？", "feedback"),
        ("提意见能上传几张图片？", "feedback"),
        ("为什么需求池里没有我的需求？", "pool_lookup"),
        ("怎么选择测试策略？", "risk"),
        ("AI 执行追踪会记录思考过程吗？", "retention"),
        ("研发需求和研发任务有什么区别？", "sources"),
        ("如何上传 PRD 生成测试用例？", "sources"),
        ("管理员怎么回复意见？", "feedback"),
        ("如何按需求 ID 查看 AI 执行追踪？", "trace"),
        ("执行追踪保留多久？", "retention"),
        ("为什么没有追踪明细？", "retention"),
        ("生成的用例漏测了怎么排查？", "diagnose"),
        ("在哪里切换测试和产品角色？", "queue"),
        ("为什么小卡空闲还有待办？", "work_counts"),
        ("待办数和待澄清数为什么不一样？", "work_counts"),
        ("如何分配历史未分配的任务？", "transfer"),
        ("转派后原来的对话和进度会保留吗？", "transfer"),
        ("如何读取禅道链接？", "sources"),
        ("禅道需求没识别怎么办？", "sources"),
        ("只有禅道 Story，必须上传 PRD 吗？", "prd"),
        ("PRD 和研发设计文档是必填的吗？", "prd"),
        ("如何确认本次分析资料？", "files"),
        ("语雀文档未读完整怎么办？", "yuque"),
        ("如何查看需求详情？", "pool"),
        ("UR 和 SR 有什么区别？", "handoff"),
        ("待你决策怎么处理？", "decision"),
        ("如何忽略本次需求的范围？", "ignore"),
        ("如何批量恢复测试点？", "edit"),
        ("全部复用为什么没有新草稿？", "generation"),
        ("保留原稿是什么意思？", "review"),
        ("为什么只显示基础检查完成？", "review"),
        ("如何使用高级搜索查用例？", "case_search"),
        ("怎样给步骤添加截图？", "case_steps"),
        ("如何回退用例版本？", "versions"),
        ("怎么打开产品问答？", "product"),
        ("产品知识助手如何追问？", "product"),
        ("如何授权产品助手？", "doc_access"),
        ("如何同步飞书文档？", "doc_access"),
        ("怎样设置业务角色？", "roles"),
        ("在哪里新建用户？", "roles"),
        ("如何调整并发上限？", "schedule"),
        ("AI 调用费用怎么算？", "ai_usage"),
        ("普通用户可以提意见吗？", "admin"),
        ("首页怎么区分禅道需求和 Bug", "routing"),
        ("今日工作概览的数字是什么意思？", "queue"),
        ("为什么只有3个任务却有226项待澄清？", "work_counts"),
        ("待澄清和疑似规则冲突会重复吗？", "work_counts"),
        ("待审核用例怎么算？", "work_counts"),
        ("复用历史用例和复用测试点的数量为什么不同？", "output"),
        ("委派时怎么选择授权资料？", "grant"),
        ("怎么安装语雀助手？", "yuque"),
        ("忽略全部测试范围会怎么样？", "ignore"),
        ("质量提示里的预期数值是什么意思？", "quality"),
        ("数字员工调度怎么设置并发上限？", "schedule"),
        ("用例采纳率怎么算？", "ai_usage"),
        ("我的意见在哪里看回复？", "feedback"),
        ("怎么调整侧栏宽度？", "layout"),
        ("用例库怎么冻结列？", "columns"),
        ("操作日志里如何回退批量修改？", "undo"),
        ("管理员怎么调整单文件上传大小限制？", "limits"),
        ("用例库的高级搜索怎么添加条件？", "case_search"),
        ("怎么回退用例版本？", "versions"),
        ("怎么给用例步骤添加截图？", "case_steps"),
        ("如何批量移动用例？", "case_move"),
        ("怎么导入禅道用例？", "case_import"),
        ("如何按客户模板导出用例？", "client_excel"),
        ("精简后怎么找回被合并的测试点？", "refine"),
        ("冒烟测试、标准测试和完整测试有什么区别？", "risk"),
        ("本次暂缓和仅完整测试有什么区别？", "impact"),
        ("辅助设计会读取公司真实代码吗？", "assist"),
        ("小卡自检为什么保留原稿？", "review"),
        ("提示链接尚未读取怎么办？", "materials"),
        ("怎么向产品数字员工追问？", "product"),
        ("查规则时为什么找不到项目专用文档？", "rule_search"),
        ("怎么把飞书文档导入知识库？", "doc_access"),
        ("怎么授权产品助手引用文档？", "doc_access"),
        ("一个账号可以同时有多个角色吗？", "roles"),
        ("需求池里的任务进度怎么计算？", "pool_find"),
        ("怎么查看成本统计？", "ai_usage"),
        ("全选本组和批量勾选是一回事吗？", "edit"),
        ("在哪里提交意见反馈？", "admin"),
        ("本人工作 3 和数字人管理 4 是什么意思？", "queue"),
        ("待处理任务（3），待澄清 226 项，为什么不一样？", "work_counts"),
        ("怎么开启自动分批分析？", "batch"),
        ("如何给数字员工改名？", "capacity"),
        ("今日工作里的新增需求分析是什么意思？", "output"),
        ("怎么查我的意见处理进度？", "feedback"),
        ("确认关联资料是什么意思？", "materials"),
        ("如何找回被误删的用例？", "remove"),
        ("怎么手动创建用例？", "case_edit"),
        ("第一次用，怎么从需求生成测试用例？", "start"),
        ("输入框里怎么换行？按回车就发出去了", "navigation"),
        ("怎么把 bug 转成回归用例？", "bug"),
        ("历史业务规则和新需求冲突了怎么办？", "rules"),
        ("怎么把业务场景聚合成端到端流程？", "scenes"),
        ("如何审核草稿并采纳入库？", "draft"),
        ("企业知识中心搜不到文档怎么办", "knowledge"),
        ("分批分析的 Token 消耗怎么算？", "usage"),
        ("审核项和检查项有什么区别？", "counts"),
        ("禅道正文内嵌图片漏读怎么办？", "inline_images"),
        ("小卡已查证和小卡已判断有什么区别？", "verification"),
        ("批量设置跳过了20项怎么办？", "selection"),
        ("大模型如何结束对话？", "pipeline"),
        ("同名草稿一定重复吗？", "audit_tips"),
        ("怎么用历史文档纯化中心勾选喂AI对比版本差异？", "archive_purify"),
        ("怎么把历史文档进入AI知识库？", "archive_purify"),
        ("怎么按产品与模块澄清现行PRD？", "feature_prd"),
        ("怎么创建测试计划并查看按版本模块执行人的多维统计报告？", "test_plans"),
        ("怎么在用例库发起在线评审并自动复核长期未使用的用例？", "case_reviews"),
    ]
    # New chapters must be discoverable from a user's question, not just their exact title.
    assert {key for _, key in queries} == set(guide.BY_ID)
    for question, key in queries:
        assert guide.search(question, "start")[0]["id"] == key, question
    for mode in ("local", "hybrid", "cloud"):
        for question, key in queries:
            res = client.post("/api/guide/ask", headers={"X-AI-Mode":mode},
                              data={"question":question, "article_id":"start"})
            assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
            item = res.json()
            assert not calls, question
            assert item["route"] == "manual" and not item["model"] and not item["fallback"], question
            article = guide.BY_ID[key]
            assert item["sources"] == [{"id":key, "title":article["title"]}]
            assert article["summary"] in item["answer"]
            if question.startswith("怎么"):
                assert article["steps"][0] in item["answer"]


def test_all_chapter_titles_match_without_model():
    for article in guide.ARTICLES:
        assert guide.direct_match(article["title"]) is article


def test_unclear_or_unsupported_questions_still_reach_model(client, monkeypatch):
    sent = []
    def reply(payload):
        sent.append(payload)
        return {"message":{"content":json.dumps({"answer":"请补充所在页面。","sources":["matrix"]})}}
    monkeypatch.setattr(ollama, "_send", reply)
    monkeypatch.setattr(settings, "LOCAL_CHAT_MODEL", "test-local")
    for question in ["帮我查 #4482 的执行追踪", "AI 执行追踪可以导出到飞书吗？", "怎么办", "删除", "这个按钮", "如何给测试点设置背景色？",
                     "什么是测试点覆盖矩阵？支持同步到 Jira 吗？", "我的覆盖率为什么突然变成38%？",
                     "虚拟数字员工的工资如何计算？", "如何给 Excel 加密？", "系统操作指引如何配置单点登录？",
                     "产品问答如何接入钉钉？", "帮我回退用例 #220 的版本", "如何批量翻译客户模板中的正文？"]:
        before = len(sent)
        res = client.post("/api/guide/ask", data={"question":question,"article_id":"matrix"})
        assert len(sent) == before + 1, question
        assert res.json()["route"] == "model" and res.json()["model"] == "test-local"

def test_guide_current_paths_and_discovery():
    assert guide.BY_ID.keys() == guide._TOPICS.keys()
    for key, phrase in [
        ("queue", "本人工作"), ("queue", "数字人管理"), ("capacity", "账号并发"), ("files", "确认本次分析资料"),
        ("work_counts", "待审核用例"), ("output", "复用历史用例"), ("quality", "预期数值"),
        ("roles", "角色管理"), ("ai_usage", "采纳率"), ("rule_search", "专用文档"),
        ("handoff", "用户需求"), ("yuque", "手动补充"), ("assist", "模拟"), ("impact", "原标准范围"),
        ("product", "高级筛选"), ("feedback", "关联分析任务"), ("trace", "仅看异常和提醒"),
        ("retention", "保留设置"), ("diagnose", "漏测"),
    ]:
        assert phrase in guide.excerpt(guide.BY_ID[key])
        assert guide.search(phrase, "start")[0]["id"] == key
    assert "今日工作概览 → 测试数字员工" not in guide.manual()
    assert "在对话区按用途选择" not in guide.manual()
    modes = guide.excerpt(guide.BY_ID["modes"])
    assert "平台管理 → Agent 管理 → 模型配置" in modes and "管理员" in modes
    assert "在顶栏选择模型模式" not in guide.manual()


@pytest.mark.parametrize("question, key, label", [
    ("分析测试范围为什么还是灰色？", "materials", "跳过并分析"),
    ("补充资料是必填的吗？", "materials", "读取补充资料"),
    ("如何安装语雀助手？", "yuque", "授权并连接"),
    ("语雀附件如何下载？", "files", "上传附件"),
    ("公司代码辅助设计是模拟的吗？", "assist", "获取公司代码辅助设计"),
    ("如何查看需求池进度？", "pool", "查看详情"),
    ("本次需求忽略此范围怎么恢复？", "ignore", "确认本次不测试"),
    ("如何拆分测试点？", "edit", "保存并重新匹配"),
    ("分批分析的 Token 消耗怎么算？", "usage", "模型调用"),
    ("冒烟测试和标准测试有什么区别？", "risk", "评估测试策略"),
    ("本次暂缓是什么意思？", "impact", "原标准范围"),
    ("怎么撤销预选？", "risk", "按策略预选"),
    ("审核项和检查项有什么区别？", "counts", "待确认"),
    ("如何使用高级搜索查用例？", "case_search", "完整编号"),
    ("管理员怎么调整单文件上传大小限制？", "limits", "语雀"),
    ("如何按用例编号查找用例？", "case_search", "高级搜索"),
    ("如何检查用例步骤完整性？", "case_steps", "关联已有"),
    ("如何用客户模板导出 Excel？", "client_excel", "预览导出"),
    ("产品知识问答怎么用？", "product", "高级筛选"),
    ("怎么授权产品助手？", "doc_access", "同步记录"),
    ("手册直答是什么意思？", "guide", "模型解答"),
    ("需求池有什么用？", "pool", "用例库"),
    ("测试点分析会调用大模型吗？", "usage", "模型调用"),
    ("模糊搜索包括用例名称和执行步骤吗？", "case_search", "4000"),
    ("如何找回已忽略的测试点？", "match", "恢复"),
    ("历史文档归档池会被小卡自动召回吗？", "archive_purify", "进入AI知识库"),
    ("如何用AI合成现行PRD？", "feature_prd", "同步至 AI 知识库"),
    ("同一条用例被多个测试计划引用时执行结果相互独立吗？", "test_plans", "多维统计报告"),
    ("怎么自动复核长期未使用的用例？", "case_reviews", "确认仍有效"),
])
def test_workflow_help(question, key, label):
    article = guide.direct_match(question)
    assert article and article["id"] == key
    assert guide.search(question, "start")[0]["id"] == key
    assert label in guide.excerpt(article)
    assert label in guide.manual().split(f'<a id="{key}"></a>')[1].split('<a id="')[0]


def test_no_confident_answer_for_unknown_or_task_specific_questions():
    for q in ("为什么我的采纳率是38%？", "如何在数字人管理里设置周末值班？", "为什么我的需求 #1234 有 226 项待澄清？", "语雀助手能替我删除附件吗？",
              "按策略预选后如何自动发布到生产环境？"):
        assert guide.direct_match(q) is None


def test_screenshot_context_with_expanded_handbook(client, monkeypatch):
    """Full question and selected chapter survive even with a smaller local window."""
    sent = []

    def reply(payload):
        sent.append(json.loads(payload["messages"][-1]["content"]))
        return {"message": {"content": json.dumps({"answer": "请核对待处理任务。", "sources": ["work_counts"]})}}

    monkeypatch.setattr(ollama, "_send", reply)
    monkeypatch.setattr(settings, "LOCAL_CHAT_MODEL", "test-local")
    question = "请核对当前待澄清总数".ljust(2000, "。")
    for size in (32768, 16384):
        monkeypatch.setattr(settings, "LOCAL_CHAT_CONTEXT", size)
        response = client.post("/api/guide/ask", data={"article_id": "work_counts", "question": question},
                               files=screenshot(), headers={"X-AI-Mode": "hybrid"})
        assert response.json()["route"] == "model"
        payload = sent[-1]
        assert payload["question"] == question and payload["current_chapter"] == "work_counts"
        assert guide.BY_ID["work_counts"]["steps"][-1] in payload["manual"]["work_counts"]
        assert guide.BY_ID["trace"]["title"] in payload["manual"]["trace"]


@pytest.mark.parametrize("question, key, label", [
    ("怎么给测试数字员工派活？", "delegate", "交给数字员工"),
    ("关联研发任务太多了怎么选？", "sources", "最多读取 20 个"),
    ("为什么有的草稿没自动修正？", "review", "保留原稿"),
    ("为什么小卡没有帮我自动决策？", "verification", "待你决策"),
    ("查证和判断有什么区别？", "verification", "已判断"),
    ("能让数字员工自动入库吗？", "review", "人工审核"),
    ("我想只生成草稿，先不要入库", "review", "原任务"),
    ("批量设置为新增，跳过20项", "selection", "跳过数"),
    ("设置为新增后能自动勾选吗？", "selection", "同步勾选"),
    ("为什么新增4却只勾选了1？", "selection", "勾选"),
    ("禅道正文内嵌图片漏读怎么办？", "inline_images", "补充 UI 截图"),
    ("正文图片 0 张是什么意思？", "inline_images", "打开禅道"),
    ("验收标准为空为什么暂停？", "inline_images", "资料范围"),
    ("主机名识别错了怎么办？", "inline_images", "原图"),
    ("图片地址待核原图是什么意思？", "inline_images", "主机名"),
    ("关联研发任务超过 20 项怎么办？", "sources", "确认读取关联任务"),
    ("为什么小卡查证了还要我确认？", "verification", "待你决策"),
    ("小卡已查证和小卡已判断有什么区别？", "verification", "查看依据"),
    ("本次未使用公司知识库是什么意思？", "verification", "公司知识库"),
    ("历史用例库会连业务数据库吗？", "verification", "业务数据库"),
    ("小卡能自己决定哪些问题？", "verification", "取舍"),
    ("读取失败，重新读取", "queue", "原任务"),
    ("处理失败，待重试", "queue", "重试"),
    ("确认关联资料", "materials", "我的待办"),
    ("今日已完成在哪里看结果？", "queue", "查看结果"),
    ("临时员工已回收怎么办？", "capacity", "待续办"),
    ("确认委派", "delegate", "历史用例库"),
    ("批量全选后为什么新增为0？", "selection", "批量设置"),
    ("批量设置跳过了20项怎么办？", "selection", "保存并重新匹配"),
    ("已新增为什么没有勾选？", "selection", "批量勾选"),
    ("新增数和勾选数为什么不一样？", "selection", "确认测试范围并生成用例"),
    ("未提取测试点怎么办？", "batch", "资料范围"),
    ("尝试重写和复核通过有什么区别？", "review", "保留原稿"),
    ("小卡自检通过后还要审核吗？", "review", "人工审核"),
    ("确认已核对自检问题会入库吗？", "review", "不会入库"),
    ("请核对风险", "review", "丢弃"),
    ("采纳按钮为什么是灰色的？", "review", "确认已核对自检问题"),
    ("脱敏占位符能当预期值吗？", "audit_tips", "授权"),
    ("同名草稿一定重复吗？", "audit_tips", "前置条件"),
    ("全部采纳和采纳已勾选有什么区别？", "draft", "未处理"),
    ("如何反选草稿？", "draft", "反选"),
    ("保存并入库", "draft", "确认执行"),
    ("生成测试用例哪些环节会调用大模型？", "pipeline", "独立复核"),
    ("大模型如何结束对话？", "pipeline", "我的待办"),
])
def test_assigned_work_in_manual_and_search(question, key, label):
    article = guide.direct_match(question)
    assert article and article["id"] == key
    assert guide.search(question, "start")[0] is article
    assert label in guide.excerpt(article)
    assert label in guide.manual().split(f'<a id="{key}"></a>')[1].split('<a id="')[0]


def test_do_not_present_case_specific_judgements_as_handbook_answers():
    for question in ("#1234 的端口应该填多少？", "帮我把需求 #4555 的草稿全部采纳", "为啥我的第 13 行显示密钥？",
                     "可以把正文图片自动同步给钉钉吗？", "小卡能帮我重置数据库权限吗？"):
        assert guide.direct_match(question) is None
