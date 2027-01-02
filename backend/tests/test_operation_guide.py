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
    assert "personal_inbox" in guide.BY_ID["queue"]["related"]
    assert "work_sidebar" in guide.BY_ID["navigation"]["related"]
    assert "context_policy" in guide.BY_ID["admin"]["related"]
    assert "context_policy" in guide.BY_ID["work_sidebar"]["related"]
    assert "work_sidebar" in guide.BY_ID["context_policy"]["related"]
    for key in ("work_sidebar", "context_policy", "execution_assets"):
        assert "context_suggestions" in guide.BY_ID[key]["related"]
        assert key in guide.BY_ID["context_suggestions"]["related"]
    for label in ("以此新建", "继续原任务", "创建新任务", "上下文保留策略", "180 天", "365 天", "保存策略"):
        assert label in md.text
    assert {"queue", "rd_focus", "story_checks", "rd_delegate", "collaboration", "case_reviews",
            "test_plans", "execution_center", "rd_patrol", "feedback"} <= set(guide.BY_ID["personal_inbox"]["related"])
    assert "「系统操作指引」右侧的「提意见」" in md.text
    assert "预览生效预期" in md.text and "仅模拟退款" in md.text
    assert "测试执行中心" in md.text and "证据中心" in md.text
    assert "实际验证覆盖率" in md.text and "修复版本" in md.text
    for key in ("test_plans", "ratio", "simple_workspace"):
        assert "execution_center" in guide.BY_ID[key]["related"]
    assert "execution_evidence" in guide.BY_ID["execution_center"]["related"]
    assert "execution_center" in guide.BY_ID["execution_evidence"]["related"]
    assert {"execution_dashboard", "execution_reports", "execution_assets"} <= set(guide.BY_ID["execution_center"]["related"])
    assert {"execution_dashboard", "execution_assets"} <= set(guide.BY_ID["execution_evidence"]["related"])
    assert "execution_reports" in guide.BY_ID["execution_dashboard"]["related"]
    assert "execution_dashboard" in guide.BY_ID["execution_reports"]["related"]
    assert "execution_evidence" in guide.BY_ID["execution_assets"]["related"]
    assert "execution_reports" in guide.BY_ID["roles"]["related"]
    for label in ("测试看板", "报告快照", "剩余风险", "发布建议", "归档到飞书", "测试资产", "整卡转赠"):
        assert label in md.text
    assert "批量解析" in md.text and "流程覆盖与回归建议" in md.text
    for key in ("prd_editor", "archive_purify"):
        assert "visual_docs" in guide.BY_ID[key]["related"]
    for key in ("figma", "impact"):
        assert "flow_review" in guide.BY_ID[key]["related"]
    assert "FIGMA_TOKEN" in md.text and "file_content:read" in md.text
    for source in ("prd_editor", "archive_purify", "sources"):
        assert "figma" in guide.BY_ID[source]["related"]
    assert "关联 PRD 评审版本" in md.text and "打开小卡任务" in md.text
    assert "对比生效版" in md.text and "快照引用" in md.text
    assert {"prd_publish", "story_impact"} <= set(guide.BY_ID["rd_review"]["related"])
    assert "评审和委派都不会自动发布" not in md.text
    assert "产品评审通过后自动同步" in md.text and "旧版归档" in md.text
    for source in ("rd_review", "rd_delegate", "knowledge", "prd_editor", "prd_files", "feature_prd",
                   "visual_docs", "product", "archive_purify", "figma"):
        assert "prd_publish" in guide.BY_ID[source]["related"]
    assert {"rd_review", "rd_delegate", "prd_editor", "knowledge"} <= set(guide.BY_ID["prd_publish"]["related"])
    delegation = guide.excerpt(guide.BY_ID["rd_delegate"])
    assert "待你决策" not in delegation and "确认范围并分析测试点" not in delegation
    assert delegation.index("生成前测试范围审核") < delegation.index("澄清结果及依据")
    assert delegation.index("保存并重新匹配") < delegation.index("确认测试范围并生成用例")
    assert "待确认" in delegation and "外链" in delegation and "图注" in delegation
    assert "默认待确认" in delegation and "未勾选" in delegation and "对照原图" in delegation
    for source in ("rd_story", "figma", "prd_editor"):
        assert "rd_review" in guide.BY_ID[source]["related"]
    for source in ("rd_review", "delegate", "matrix"):
        assert "rd_delegate" in guide.BY_ID[source]["related"]
    assert "并发锁座" in md.text and "阶梯退票" in md.text and "座位图图例" in md.text
    assert {"impact", "risk"} <= set(guide.BY_ID["scenes"]["related"])
    assert "下载手册" not in md.text
    assert "「所属产品」下拉" in md.text and "「日常研发」" in md.text
    assert "我的产品 → 新建产品" in md.text and "产品团队 → 编辑团队" in md.text
    assert "项目交付 → 新建交付项目" in md.text and "其他关联产品" in md.text
    assert "暂不关联版本" in md.text and "调整版本" in md.text and "待关联版本" in md.text
    assert "迭代与版本」页点「规划版本" in md.text and "→ 新建版本" not in md.text
    assert "重置筛选" in md.text and "计划结束" in md.text
    assert "执行总览" in md.text and "需求跟踪矩阵" in md.text and "测试总览" in md.text
    assert "rd_project_tracking" in guide.BY_ID["rd_project"]["related"]
    assert "rd_execution" in guide.BY_ID["rd_focus"]["related"]
    assert "rd_dashboard" in guide.BY_ID["rd_overview"]["related"]
    assert "rd_risk" in guide.BY_ID["rd_release"]["related"]
    assert "rd_patrol" in guide.BY_ID["rd_focus"]["related"]
    assert "跨项目研发大盘" in md.text and "发布风险评估" in md.text and "数字员工巡检" in md.text
    assert "rd_matrix" in guide.BY_ID["rd_progress"]["related"]
    assert "rd_track_plan" in guide.BY_ID["rd_qa"]["related"]
    assert "跟踪计划" in md.text and "正式绑定" in md.text
    assert "rd_testing" in guide.BY_ID["rd_qa"]["related"]
    for source in ("work_sidebar", "navigation", "home_files", "simple_workspace", "product_workspace", "work_skills"):
        assert "home_local" in guide.BY_ID[source]["related"]
        assert source in guide.BY_ID["home_local"]["related"]
    assert "不授予目录权限" not in md.text
    assert "product_workspace" in guide.BY_ID["simple_workspace"]["related"]
    assert "product_workspace" in guide.BY_ID["home_files"]["related"]
    assert "product_workspace" in guide.BY_ID["rd_product"]["related"]
    assert "work_sidebar" in guide.BY_ID["product_workspace"]["related"]
    assert "product_workspace" in guide.BY_ID["navigation"]["related"]
    assert "rd_product" in guide.BY_ID["rd_iteration"]["related"]
    assert "rd_iteration" in guide.BY_ID["rd_project"]["related"]
    assert "rd_project" in guide.BY_ID["rd_iteration"]["related"]
    assert {"rd_request", "rd_story", "rd_task", "rd_qa", "rd_release"} <= set(guide.BY_ID["rd_iteration"]["related"])
    assert "rd_project" in guide.BY_ID["roles"]["related"]
    assert "desk_assistant" in guide.BY_ID["navigation"]["related"]
    for new, sources in [
        ("work_skills", ("navigation", "routing", "home_shortcuts", "home_files", "work_sidebar", "context_suggestions", "scene_models")),
        ("story_desk", ("desk_assistant", "rd_matrix", "routing")),
        ("story_links", ("story_desk", "pool")),
        ("group_decisions", ("decision", "edit", "matrix")),
        ("rd_cockpit", ("navigation", "story_desk", "rd_dashboard", "rd_patrol", "rd_risk", "demo_workspace")),
        ("demo_workspace", ("rd_cockpit", "desk_assistant")),
        ("ai_efficiency", ("ai_usage", "costs", "review", "rd_cockpit")),
        ("story_impact", ("story_desk", "rd_review", "scene_models")),
        ("prd_precheck", ("rd_story", "rd_review", "rd_iteration", "prd_editor", "prd_publish",
                          "story_impact", "scene_models", "roles", "ai_usage")),
        ("story_checks", ("story_desk", "rd_qa", "story_impact")),
        ("risk_followup", ("rd_patrol", "collaboration", "rd_risk")),
        ("ai_activity", ("ai_usage", "trace", "job_process")),
        ("job_process", ("history", "usage", "pipeline", "ai_activity", "tabs", "batch", "assist")),
    ]:
        assert all(new in guide.BY_ID[key]["related"] for key in sources)
        assert guide.BY_ID[new]["steps"][-1] in md.text
    for entry in ("desk_assistant", "rd_task", "rd_risk"):
        assert "collaboration" in guide.BY_ID[entry]["related"]
    assert {"desk_assistant", "rd_task", "rd_qa", "rd_release"} <= set(guide.BY_ID["collaboration"]["related"])
    assert "确认启动" in md.text and "确认催办" in md.text
    assert {"routing", "rd_risk", "case_reviews", "prd_editor"} <= set(guide.BY_ID["desk_assistant"]["related"])
    assert "单独输入数字或 # 加数字会按禅道研发需求处理" not in md.text


def test_navigation_paths_in_manual(client):
    manual = client.get("/api/guide/manual.md").text
    for key, paths in {
        "work_sidebar": ("右键", "置顶", "取消置顶", "重命名", "删除", "编辑项目", "本地资料",
                         "最长支持一年", "30 条", "重试", "最后一次活动", "查找任务", "刷新任务列表",
                         "收起侧栏", "自动加宽", "抽屉"),
        "home_shortcuts": ("左侧「最近」", "继续原任务", "确认删除"),
        "context_policy": ("活跃期", "完整历史", "最长支持一年"),
        "home_local": ("我的项目", "会员卡相关", "不关联", "创建并添加资料", "编辑项目", "如何连接本地助手", "下载本地助手",
                       "检查连接", "添加文件", "添加文件夹", "自动检索", "查看原文", "确认移除",
                       "确认发送给 AI", "本次允许云端模型", "原文件"),
        "product_workspace": ("研发管理 → 我的产品", "工作空间", "下载本地助手", "检查连接", "添加文件夹",
                              "解除授权", "上次查询", "查看变化", "已查阅", "确认发送", "允许本次发送到云端模型",
                              "AI Native 首页", "选择产品", "记住来源", "常用资料", "取消记忆"),
        "navigation": ("首页", "首页概览", "返回首页", "传统风格", "AI Native 风格", "退出登录",
                       "「继续对话」「需求池」「用例库」「知识库」「更多操作」", "快捷提问", "常用页面", "悬停"),
        "desk_assistant": ("更多操作 → 快捷提问 → 查研发进度", "近一周发版风险", "新对话"),
        "demo_workspace": ("更多操作 → 快捷提问 → 查研发进度", "更多操作 → 快捷提问 → 近一周发版风险"),
        "work_skills": ("工作方法", "搜索技能", "步骤", "智能推荐", "采纳", "忽略", "手动指定", "最多 3 项",
                        "直接处理", "新任务", "资料库", "账号", "头脑风暴", "需求澄清", "制定计划", "系统化排查",
                        "测试驱动", "反向评审", "多方案对比", "影响范围分析", "交付前验证", "复盘总结", "信息整理", "多角色评审"),
        "routing": ("最多三项", "生成测试用例", "组织用例评审", "我的 Bug", "写 PRD", "查产品规则",
                    "查研发进度", "研发人员", "多个岗位", "通用提示", "文档技能"),
        "simple_workspace": ("个人设置 → 本地记忆", "个人设置 → 我的记忆", "Ctrl+K", "⌘K", "业务规则",
                             "新建测试计划", "多维统计报告", "长期未使用自动复核", "上传文档（含 Figma）"),
        "rd_cockpit": ("需求中心 → 决策与度量 → 研发决策驾驶舱", "需求池权限", "更多操作 → 常用页面"),
        "ai_efficiency": ("需求中心 → 决策与度量 → AI 效能评估", "平台管理 → AI 观测与安全 → AI 效能评估"),
        "admin": ("AI 配置与调度", "AI 观测与安全", "系统管理", "文件与导出授权", "AI 安全事件", "AI 效能评估"),
        "product": ("首页 → 产品 Agent → 产品知识问答", "标准产品", "查看本地原文", "排版预览", "定位引用", "禅道原链接", "按 Esc 返回文档"),
        "roles": ("平台管理 → 系统管理 → 用户与角色", "新建用户", "标准产品学习", "平台管理 → 系统管理 → 文件与导出授权"),
        "ai_security": ("平台管理 → AI 观测与安全 → AI 安全事件",),
        "knowledge_access": ("平台管理 → AI 观测与安全 → AI 安全事件",),
        "schedule": ("平台管理 → AI 配置与调度 → 数字员工调度",),
        "modes": ("平台管理 → AI 配置与调度 → 模型配置", "ChatGPT 模式"),
        "scene_models": ("平台管理 → AI 配置与调度 → 模型配置", "四种模式", "应用推荐搭配", "首页工作方法", "14 个场景"),
        "model_evaluation": ("平台管理 → AI 配置与调度 → 模型配置", "AI 观测与安全 → AI 调用与反馈 → 调用统计"),
        "credentials": ("平台管理 → AI 配置与调度 → 模型配置 → 云端密钥", "OpenAI"),
        "ai_usage": ("平台管理 → AI 观测与安全 → AI 调用与反馈", "调用统计", "Token 消耗", "成本统计", "反馈与采纳率"),
        "trace": ("平台管理 → AI 观测与安全 → AI 执行追踪",),
        "limits": ("平台管理 → 系统管理 → 系统参数配置",),
        "undo": ("平台管理 → 系统管理 → 操作日志",),
        "feedback": ("个人设置 → 我的意见", "平台管理 → 系统管理 → 意见管理"),
        "guide": ("关闭指引", "原来", "ChatGPT 模式", "重新勾选"),
    }.items():
        chapter = manual.split(f'<a id="{key}"></a>', 1)[1].split('<a id=', 1)[0]
        for path in paths:
            assert path in chapter, (key, path)
    for obsolete in ("在顶栏切换风格", "账号菜单", "返回工作台", "返回 AI 对话", "工作台 →",
                     "平台管理 → 组织与权限", "平台管理 → AI 安全治理", "平台管理 → Agent 管理", "平台管理 → AI 使用分析", "AI 使用分析 →"):
        assert obsolete not in manual
    assert {"admin", "simple_workspace", "feedback", "product", "desk_assistant", "home_files"} <= set(guide.BY_ID["navigation"]["related"])
    for retired in ("更多提问", "在常用操作下方点「查研发进度」", "打开需求池、研发决策驾驶舱、用例库或知识库",
                    "更多操作 → 常用页面 → 需求池", "常用页面」按权限提供需求池"):
        assert retired not in manual
    assert "pool" in guide.BY_ID["navigation"]["related"]
    assert {"simple_workspace", "home_files", "home_shortcuts", "roles"} <= set(guide.BY_ID["routing"]["related"])
    for key in ("navigation", "simple_workspace", "home_files", "home_shortcuts"):
        assert "work_sidebar" in guide.BY_ID[key]["related"]
        chapter = guide.excerpt(guide.BY_ID[key])
        assert "左侧「最近」" in chapter
        assert "「历史对话」" not in chapter and "最多 100 条" not in chapter
    assert {"roles", "ai_security", "modes", "ai_usage", "ai_efficiency", "trace", "limits", "feedback", "undo", "runtime"} <= set(guide.BY_ID["admin"]["related"])


def test_chapter_questions(client):
    articles = client.get("/api/guide").json()["articles"]
    manual = client.get("/api/guide/manual.md").text
    seen = set()
    for item in articles:
        chapter = manual.split(f'<a id="{item["id"]}"></a>', 1)[1].split('<a id=', 1)[0]
        for entry in item["questions"]:
            question = entry["text"]
            assert question.strip() and question not in seen and question in chapter
            seen.add(question)
            assert guide.direct_match(question)["id"] == item["id"]
            assert entry["answer"] and all(line and line in chapter for line in entry["answer"])
    missing = [a["id"] for a in articles if not a["questions"]]
    assert not missing, f"章节缺少常见问答 {missing}"
    assert len(seen) >= 321
    assert guide.direct_match("现行 PRD 版本冲突怎么办？请帮我覆盖 #123 的内容") is None
    for key, prompt, expected in [
        ("navigation", "输入框里怎么换行？按回车就发出去了", "Shift"),
        ("navigation", "在哪里切换首页风格？", "个人设置"),
        ("navigation", "怎么返回首页？", "首页概览"),
        ("navigation", "怎么退出登录？", "个人设置"),
        ("navigation", "个人设置里有哪些功能？", "我的意见"),
        ("navigation", "首页有哪些快捷操作？", "产品知识问答"),
        ("navigation", "首页按钮的功能说明在哪里？", "悬停"),
        ("navigation", "点快捷提问会发出我的草稿吗？", "草稿保留"),
        ("navigation", "首页的更多操作里有什么？", "「常用页面」只提供「研发决策驾驶舱」"),
        ("navigation", "手机上需求池放在哪里？", "「需求池」「用例库」"),
        ("navigation", "继续对话和左侧最近有什么区别？", "小卡测试助手"),
        ("navigation", "首页的用例库和知识库去哪了？", "直接点"),
        ("navigation", "手机上怎么打开用例库和知识库？", "同一行"),
        ("navigation", "为什么首页有知识库却没有用例库？", "测试权限"),
        ("navigation", "首页的查研发进度去哪了？", "第一项"),
        ("work_skills", "首页推荐的技能会自动使用吗？", "采纳"),
        ("work_skills", "头脑风暴一直转圈，怎么停止生成或重试？", "重新生成"),
        ("work_skills", "为什么新对话也提示云端额度不足？", "北京时间零点"),
        ("product", "产品问答为什么只显示进度和字数？", "引用和权限复核"),
        ("work_skills", "技能的智能推荐和推荐参考有什么区别？", "确认复用"),
        ("work_skills", "如何同时使用多个技能？", "最多 3 项"),
        ("work_skills", "怎样移除一个技能或关闭本次推荐？", "直接处理"),
        ("work_skills", "追问时需要重新选技能吗？", "资料库"),
        ("work_skills", "头脑风暴追问时能参考几轮对话？", "最近连续 3 轮"),
        ("work_sidebar", "继续原任务能找回勾选的技能吗？", "上次发送"),
        ("modes", "普通账号能单独切换首页工作方法的模型模式吗？", "普通账号跟随平台"),
        ("work_skills", "选了技能为什么查进度时没有调用模型？", "业务数据"),
        ("work_skills", "用头脑风暴设计方案时会读取业务资料吗？", "不读取业务库"),
        ("work_skills", "工作方法暂时无法读取怎么办？", "重试"),
        ("work_skills", "选择技能后会自动把项目里的本地资料发给模型吗？", "确认发送给 AI"),
        ("home_local", "用工作方法分析项目里的本地资料要怎么操作？", "所选方法"),
        ("work_skills", "选了交付前验证就能自动发版吗？", "审核"),
        ("home_shortcuts", "工作方法、文档技能和我的技能有什么区别？", "个人指令"),
        ("home_files", "选了工作方法会自动把文档发给模型吗？", "用模型深入分析"),
        ("work_sidebar", "怎么收起首页左侧栏？", "展开"),
        ("work_sidebar", "怎么让首页聊天框更宽？", "自动加宽"),
        ("work_sidebar", "首页侧栏的历史去哪了？", "最长支持一年"),
        ("work_sidebar", "首页输入框旁的历史对话去哪了？", "左侧「最近」"),
        ("work_sidebar", "收起侧栏后怎么查找任务？", "搜索框"),
        ("work_sidebar", "最近能查多久的记录？", "标题右侧"),
        ("work_sidebar", "在哪里回看一条任务里的历史对话？", "展开「历史对话」"),
        ("work_sidebar", "首页有临时附件时怎么切换任务？", "先移除临时附件"),
        ("work_sidebar", "最近的任务怎么加载更多？", "30 条"),
        ("work_sidebar", "加载更早的任务失败怎么办？", "重试"),
        ("work_sidebar", "删除个人项目会删掉旧任务吗？", "原记录"),
        ("work_sidebar", "首页对话怎么右键置顶或重命名？", "取消置顶"),
        ("work_sidebar", "右键删除对话会删掉测试任务吗？", "测试任务"),
        ("home_local", "不关联研发项目也能添加本地文件吗？", "创建并添加资料"),
        ("home_local", "我的项目怎么添加多个文件和文件夹？", "多选"),
        ("home_local", "换个对话还会自动检索本地资料吗？", "查看原文"),
        ("home_local", "个人项目会把本地资料自动发给模型吗？", "本次允许云端模型"),
        ("home_local", "另一个项目能查到我的文件吗？", "资料库"),
        ("home_local", "取消编辑项目会撤销文件授权吗？", "立即生效"),
        ("home_local", "只想在本机搜索，不记录提问怎么办？", "在本机查"),
        ("home_local", "只想在本机搜索，不记录提问怎么办？", "不写入"),
        ("home_local", "怎么解除整个个人项目的本机授权？", "全部移除"),
        ("home_local", "移除本地资料会删除原文件吗？", "确认移除"),
        ("home_local", "单独授权的文件更新后为什么搜不到了？", "重新添加"),
        ("product_workspace", "我的项目和产品工作空间共用授权吗？", "单独授权"),
        ("home_files", "每次都要重新上传本机文档吗？", "我的项目"),
        ("work_sidebar", "怎么把任务放进我的项目？", "研发项目"),
        ("work_sidebar", "新任务会自动归到哪个项目？", "任务草稿"),
        ("work_sidebar", "复用方法会自动发给大模型吗？", "不会自动"),
        ("work_sidebar", "怎么继续原任务？", "小卡"),
        ("work_sidebar", "以此新建会复制上次的测试结果吗？", "证据"),
        ("work_sidebar", "项目知识会自动发给大模型吗？", "不会自动"),
        ("work_sidebar", "为什么不能删除我的项目？", "移出项目"),
        ("work_sidebar", "以此新建后还能挑选参考资料吗？", "推荐参考"),
        ("context_suggestions", "新任务什么时候会推荐相似历史任务？", "至少两个字"),
        ("context_suggestions", "怎么只看当前项目的推荐？", "我的项目"),
        ("context_suggestions", "新任务怎么复用上下文？", "个人草稿"),
        ("context_suggestions", "为什么不能勾选第七条推荐？", "最多 6 条"),
        ("context_suggestions", "为什么没有推荐上次的任务？", "完整历史"),
        ("context_suggestions", "忽略推荐会保存勾选吗？", "不保存"),
        ("context_suggestions", "确认复用会自动发给模型吗？", "插入输入框"),
        ("context_suggestions", "怎么改选或清空当前任务参考？", "确认取消复用"),
        ("context_suggestions", "已确认的参考失效了怎么办？", "重新选择"),
        ("execution_assets", "在首页确认复用经验会运行脚本吗？", "不会运行"),
        ("context_policy", "推荐参考也受上下文保留策略限制吗？", "新任务"),
        ("context_policy", "置顶任务会延长上下文保留时间吗？", "最后一次活动"),
        ("context_policy", "一年后还能继续原任务吗？", "索引"),
        ("context_policy", "完整历史设成两年，最近能看两年吗？", "最长支持一年"),
        ("context_policy", "管理员在哪里设置上下文保留策略？", "系统参数配置"),
        ("context_policy", "项目知识和已审核经验可以长期保留吗？", "长期"),
        ("context_policy", "上下文保留策略怎么恢复默认？", "保存策略"),
        ("navigation", "怎么从全部功能打开首页常用操作？", "全部功能"),
        ("guide", "怎么关闭操作指引，回到刚才的页面？", "关闭指引"),
        ("simple_workspace", "全部功能为什么搜不到某个入口？", "权限"),
        ("simple_workspace", "怎么从全部功能打开测试执行中心？", "测试执行中心"),
        ("simple_workspace", "搜索测试报告后该打开哪一页？", "同名页签"),
        ("simple_workspace", "为什么要先选择产品或项目？", "详情"),
        ("simple_workspace", "怎么按旧名称找功能？", "AI 使用分析"),
        ("simple_workspace", "本地记忆和我的记忆有什么区别？", "长期记忆"),
        ("simple_workspace", "首页输入框的岗位示例能用 Tab 补齐吗？", "不能用 Tab 补齐"),
        ("admin", "为什么我的平台管理菜单比管理员少？", "测试权限"),
        ("admin", "在哪里查看数字员工列表？", "AI 配置与调度"),
        ("admin", "系统管理里有哪些功能？", "文件与导出授权"),
        ("pool", "如何进入需求中心？", "研发决策驾驶舱"),
        ("demo_workspace", "怎么一键删除演示数据？", "确认删除"),
        ("demo_workspace", "独立演示站的账号和口令在哪里？", "主持人"),
        ("demo_workspace", "如何用演示数据展示研发进度和发版风险？", "新对话"),
        ("pool", "如何查看需求详情？", "首页直接点「需求池」"),
        ("pool", "首页怎么打开需求池？", "首页直接点「需求池」"),
        ("pool", "为什么我的首页看不到需求池？", "没有需求池权限"),
        ("pool", "从首页怎么查历史用例和业务规则？", "首页直接点"),
        ("rd_cockpit", "研发决策驾驶舱在哪里？", "更多操作 → 常用页面"),
        ("rd_cockpit", "为什么打开需求中心直接进入驾驶舱？", "需求池权限"),
        ("ai_efficiency", "在哪里查看 AI 效能评估？", "平台管理 → AI 观测与安全"),
        ("roles", "权限管理在哪里？", "下载原件"),
        ("roles", "在哪里新建用户？", "用户与角色"),
        ("roles", "如何修改已有用户的角色？", "保存"),
        ("ai_usage", "在哪里看反馈与采纳率？", "AI 调用与反馈"),
        ("ai_usage", "普通成员能看团队的调用统计吗？", "本人"),
        ("feedback", "我的意见在哪里看回复？", "个人设置"),
        ("feedback", "管理员怎么回复意见？", "系统管理"),
        ("undo", "操作日志在哪里？", "测试权限"),
        ("ai_activity", "AI 处理过程在哪里打开？", "系统操作指引"),
        ("ai_activity", "怎么查看这条回答调用了哪些模型？", "最近 6 次"),
        ("ai_activity", "为什么加载更早记录后不自动刷新了？", "返回最新"),
        ("job_process", "小卡显示 Token 部分或未提供是什么意思？", "未知"),
        ("ai_activity", "可以查看 AI 的完整思考过程吗？", "内部推理"),
        ("ai_activity", "为什么我的 AI 调用比提问次数多？", "重试"),
        ("ai_activity", "查看 AI 处理过程会消耗 Token 吗？", "不会调用模型"),
        ("job_process", "小卡一直显示提取测试点，怎么查看进度？", "查看全部步骤"),
        ("job_process", "为什么分批分析和处理过程的模型调用次数不同？", "任务用量"),
        ("job_process", "为什么旧对话没有完整的处理步骤？", "不会补录"),
        ("job_process", "处理过程中为什么看不到结果评分？", "处理结束"),
        ("job_process", "为什么后台任务还在排队，追问却已结束？", "各自显示进度"),
        ("roles", "从首页写 PRD 和组织用例评审分别需要什么权限？", "平台「测试」角色"),
        ("routing", "首页只输入编号为什么还要选择？", "查研发进度"),
        ("routing", "为什么测试和产品看到的首页输入框提示不一样？", "查产品规则"),
        ("routing", "有多个岗位或没分配岗位时，首页输入框提示什么？", "通用提示"),
        ("routing", "首页如何区分查研发进度和查需求全景？", "查看禅道需求"),
        ("routing", "首页提交测试问题前要先添加助手吗？", "空白助手"),
        ("tabs", "小卡还在回复，能从首页再提一个测试问题吗？", "新建独立助手"),
        ("tabs", "临时提问排队时可以关闭网页吗？", "保持页面打开"),
        ("tabs", "首页能同时处理多个任务吗？", "共享并发额度"),
        ("delegate", "小卡都忙时，自动分配会怎样？", "自动排队"),
        ("delegate", "指定的小卡忙，能自动换人吗？", "等待指定"),
        ("delegate", "多项任务排队时谁先处理？", "同级"),
        ("sources", "首页选自己测试后还要再点读取需求吗？", "后台读取"),
        ("sources", "怎么用禅道号编写用例？", "用例编写 禅道号4482"),
        ("sources", "首页只输入「编写用例」，怎么补充禅道号？", "下一步"),
        ("sources", "在小卡的新对话里编写用例，补完禅道号后怎么继续？", "确认执行"),
        ("sources", "关闭禅道号弹窗会丢失原来的要求吗？", "保留原输入"),
        ("sources", "可以只上传 PRD 生成用例吗？", "确认资料并分析"),
        ("queue", "首页哪里能看到我自己和小卡的任务进度？", "今天需要你处理"),
        ("queue", "如何从首页待办进入评审单？", "指派给我的评审单"),
        ("queue", "本人工作旁边的数字包括评审单吗？", "每张评审单算一项"),
        ("case_reviews", "为什么首页待办里没有指派给我的评审单？", "指派给我"),
        ("work_counts", "评审单里的待审数算入待审核用例吗？", "分开统计"),
        ("queue", "首页只显示四条任务进度，其他任务在哪看？", "查看全部进度"),
        ("queue", "任务排队要不要重新提交？", "已等待"),
        ("queue", "为什么要排队？", "并发上限"),
        ("queue", "自己测试时读取失败怎么办？", "原任务"),
        ("queue", "提问已排队，怎么回到原来的助手？", "点对应助手"),
        ("delegate", "提示排队任务已达上限怎么办？", "本次未入队"),
        ("work_counts", "排队中的任务算待办吗？", "分开"),
        ("sources", "输入禅道号后为什么只回答问题？", "点击下方指令"),
        ("desk_assistant", "在首页怎么查需求进展和上线时间？", "目标发布日期"),
        ("desk_assistant", "首页怎么写 PRD？", "新建 PRD"),
        ("desk_assistant", "怎么找回首页收起的常用问题？", "更多操作 → 快捷提问"),
        ("desk_assistant", "上传文件后为什么看不到快捷提问？", "文档技能"),
        ("desk_assistant", "首页怎么查近一周发版风险？", "快捷提问"),
        ("navigation", "首页有哪些常用操作？", "查版本状态"),
        ("home_files", "从首页写用例可以上传 PRD 吗？", "确认资料并分析"),
        ("desk_assistant", "怎么从首页选用户需求写 PRD？", "创建并编辑"),
        ("desk_assistant", "首页查版本状态只看近一周吗？", "不限近一周"),
        ("product", "没有产品角色怎么在首页查产品知识？", "当前修订设为公开"),
        ("product", "产品知识问答一直转圈，怎么查看进度？", "展开或收起"),
        ("product", "产品知识问答如何上传文档或粘贴截图？", "12000 字"),
        ("product", "产品问答怎么查看本地原文和语雀参考？", "本地知识快照"),
        ("product", "产品问答怎么查看本地原文和语雀参考？", "语雀、飞书"),
        ("product", "本地原文的表格显示不全，怎么查看整行？", "横向滚动"),
        ("product", "怎么定位引用的表格行并核对原始文本？", "高亮引用所在的表格行"),
        ("product", "产品问答在哪里打开禅道原链接？", "新窗口"),
        ("product", "为什么有些引用没有禅道原链接？", "不会按编号拼接链接"),
        ("knowledge_access", "仅问答账号能打开引用里的禅道原链接吗？", "只有摘要权限"),
        ("product", "产品问答里怎么放大查看图片和流程图？", "缩放"),
        ("product", "查看本地原文时，表格里的图片在哪里？", "表格单元格"),
        ("product", "本地原文里的流程图没画出来，怎么查源码？", "「原文」核对源码"),
        ("product", "引用里的图片不显示，会自动从外网加载吗？", "外链图片不会自动加载"),
        ("product", "看引用配图会把原图发给模型吗？", "不会把原图发送给模型"),
        ("product", "上传给产品问答的截图和引用配图有什么区别？", "本轮背景"),
        ("product", "上传给产品问答的截图和引用配图有什么区别？", "PRD 评审版"),
        ("knowledge_access", "能看产品问答里的配图就能下载原件吗？", "下载原件另需文件授权"),
        ("image_storage", "产品问答里的配图还没迁到 OSS，能看吗？", "原数据库或磁盘"),
        ("story_desk", "需求全景能用禅道编号查吗？", "平台测试权限"),
        ("story_desk", "为什么需求全景里有两个相同编号？", "不会自动合并"),
        ("story_desk", "怎么查我正在处理的用户需求？", "我的"),
        ("story_desk", "需求全景能看到同事的 AI 分析吗？", "本人"),
        ("story_desk", "禅道状态能证明版本已发布吗？", "本地版本"),
        ("story_desk", "没有禅道编号的个人分析在哪里看？", "未编号"),
        ("story_desk", "怎么在首页按来源查需求全景？", "查看禅道需求"),
        ("story_links", "禅道关联失效怎么办？", "解除失效关联"),
        ("story_links", "谁能关联或解除禅道需求？", "项目管理员"),
        ("story_links", "为什么有 AI 分析却不能关联？", "正式"),
        ("story_links", "解除关联会删除禅道需求吗？", "不删除"),
        ("story_desk", "传统风格首页哪些功能是演示？", "查看流程演示"),
        ("story_desk", "产品 Agent 和测试工作台在哪里看真实需求？", "研发需求与验收"),
        ("story_desk", "切到测试视角能看到用例详情吗？", "平台测试权限"),
        ("story_impact", "AI 评审会自动通过产品评审吗？", "不会"),
        ("group_decisions", "归并澄清会自动确认测试范围吗？", "不会自动确认"),
        ("group_decisions", "为什么归并澄清按钮不可用？", "保存并重新匹配"),
        ("group_decisions", "在哪里查看归并澄清记录？", "已归并"),
        ("group_decisions", "为什么相似的测试点没有归到一起？", "厂商"),
        ("rd_cockpit", "驾驶舱里的个人待办会随团队筛选变化吗？", "独立"),
        ("rd_cockpit", "如何从驾驶舱查看验收依据缺口？", "发布风险评估"),
        ("rd_cockpit", "驾驶舱怎么只看受阻版本？", "版本风险与验收依据"),
        ("ai_efficiency", "为什么 AI 效能评估中的成本不是全部调用费用？", "完整计价"),
        ("ai_efficiency", "草稿前自主完成率和自主处理占比有什么区别？", "自检"),
        ("ai_efficiency", "矩阵样本评测需要准备哪些文件？", "JSON"),
        ("ai_efficiency", "矩阵评测提示测试点编号必须唯一且逐一标注怎么办？", "rule_by_point"),
        ("ai_efficiency", "哪些复用建议会算作错误复用？", "允许复用"),
        ("ai_efficiency", "为什么 P0 漏测率和错误复用率都没有数值？", "分母"),
        ("ai_efficiency", "历史评测能下载原始样本吗？", "30 次"),
        ("story_impact", "AI 评审和提交前的 AI 预检有什么区别？", "所选版本"),
        ("rd_story", "可以跳过预检直接送审吗？", "确认提交产品评审"),
        ("rd_review", "换了送审版本要重新预检吗？", "重新预检"),
        ("rd_iteration", "两人协作怎么从提需求到发布版本？", "跳过预检"),
        ("prd_editor", "PRD 没保存能预检吗？", "开始预检"),
        ("prd_publish", "AI 预检后草稿就会同步到知识库吗？", "确认通过"),
        ("scene_models", "管理员在哪里配置 AI 预检模型？", "PRD 智能评审"),
        ("roles", "有项目产品岗位，为什么不能预检 PRD？", "平台"),
        ("ai_usage", "在哪里看我做 AI 预检用的模型和费用？", "成本统计"),
        ("prd_precheck", "AI 预检会把哪些资料发给模型？", "18,000 字"),
        ("prd_precheck", "产品账号能预检哪些文档和规则？", "产品助手"),
        ("prd_precheck", "只填链接时 AI 预检会读取外部 PRD 吗？", "验收标准"),
        ("prd_precheck", "为什么预检用同一篇 PRD 的上一版对照？", "仍生效"),
        ("prd_precheck", "AI 预检没有匹配到现行规则怎么办？", "人工核对"),
        ("prd_precheck", "如何核实预检提示的规则冲突？", "来源版本"),
        ("prd_precheck", "AI 预检失败后还能提交吗？", "跳过预检"),
        ("prd_precheck", "为什么 AI 预检按钮是灰色的？", "平台产品"),
        ("prd_precheck", "PRD 预检会产生费用吗？", "云端"),
        ("prd_precheck", "切换 ChatGPT 模式后预检会上传 PRD 吗？", "只在本机"),
        ("visual_docs", "ChatGPT 模式会把归档图片发到云端吗？", "只在本机"),
        ("story_impact", "PRD 变更后为什么没有文字差异？", "快照"),
        ("story_impact", "匹配到变更文字的用例一定要重测吗？", "5 条"),
        ("story_checks", "测试计划都通过了为什么还有缺少证据？", "候选证据"),
        ("story_checks", "如何登记验收依据？", "测试执行人"),
        ("story_checks", "如何从验收依据打开小卡任务？", "可追溯的采纳记录"),
        ("story_checks", "验收依据失效后怎么处理？", "重新登记"),
        ("rd_risk", "发布风险评估怎么统计验收依据？", "有效数"),
        ("rd_patrol", "巡检什么时候提醒发版人补验收依据？", "3 天"),
        ("rd_release", "版本发布什么时候要填例外理由？", "补救安排"),
        ("story_checks", "复核待办能让管理员代答吗？", "本人"),
        ("risk_followup", "为什么已决策的风险还没解除？", "已执行"),
        ("risk_followup", "巡检风险解除后会自动发版吗？", "发版人"),
        ("risk_followup", "为什么把需求移出版本后还显示待核实？", "移出版本"),
        ("desk_assistant", "首页发版风险里的近一周怎么算？", "北京时间"),
        ("desk_assistant", "怎么从首页组织用例评审？", "发起在线评审"),
        ("desk_assistant", "首页查与我相关的 Bug 包括哪些？", "修复人"),
        ("desk_assistant", "首页怎么查今天的待办？", "研发管理"),
        ("desk_assistant", "怎么在首页评估指定版本能否上线？", "发布风险评估"),
        ("desk_assistant", "打开业务页面后如何继续追问？", "新对话"),
        ("home_shortcuts", "怎么关闭首页的临时会话卡片？", "右上角的「×」"),
        ("home_shortcuts", "关闭首页回复会删除历史对话吗？", "确认删除"),
        ("home_shortcuts", "怎么把首页对话置顶？", "左侧「最近」"),
        ("home_files", "首页文档分析摘要在哪里看？", "左侧「最近」"),
        ("product", "产品知识问答怎么查看历史对话和复用问题？", "最近 30 轮"),
        ("home_shortcuts", "关闭首页卡片后还能继续追问吗？", "本轮上下文"),
        ("collaboration", "怎么从研发需求或版本启动协作？", "确认启动"),
        ("collaboration", "谁可以启动和停止任务协作？", "项目管理员"),
        ("collaboration", "为什么协作预览里没有确认启动按钮？", "至少有一个可交接的步骤"),
        ("collaboration", "任务协作为什么只能登记工时，不能提交结果？", "进行中"),
        ("collaboration", "开发完成后会自动交给谁？", "产品验收"),
        ("collaboration", "任务协作里没有执行人怎么办？", "补齐分工"),
        ("collaboration", "任务协作会发飞书或邮件吗？", "只发站内消息"),
        ("collaboration", "确认提交产品验收结果会发生什么？", "验收通过"),
        ("collaboration", "协作任务标为暂不做还会催办吗？", "恢复跟进"),
        ("collaboration", "如何查看任务协作的操作记录？", "协作动态"),
        ("rd_dispatch", "任务标为「暂不做」后怎么恢复跟进？", "协作"),
        ("collaboration", "怎么在任务协作里登记工时和提交结果？", "确认登记"),
        ("collaboration", "任务协作会自动审批或发布吗？", "进入业务页"),
        ("collaboration", "系统什么时候自动催办？", "北京时间"),
        ("collaboration", "为什么今天不能再次催办？", "最多一次"),
        ("collaboration", "需求和版本同时跟踪一个任务，会重复催办吗？", "同一项目"),
        ("collaboration", "其他成员能看到我的任务协作消息吗？", "正文只有接收人可见"),
        ("collaboration", "协作停止后如何重新启动？", "重新预览"),
        ("collaboration", "任务协作的未读消息在哪里？", "标为已读"),
        ("collaboration", "停止协作会撤销工时吗？", "保留"),
        ("routing", "首页点用模型识别会发送哪些内容？", "问题"),
        ("scene_models", "管理员在哪里设置首页意图识别模型？", "首页意图识别"),
        ("scene_models", "管理员在哪里设置首页工作方法模型？", "首页工作方法"),
        ("ai_activity", "怎么核对首页工作方法实际用了哪个模型？", "AI 处理过程"),
        ("scene_models", "推荐搭配会把首页工作方法切到 DeepSeek 吗？", "仍用 GPT-6 Luna"),
        ("modes", "如何一键切换到 ChatGPT 模式？", "GPT-6"),
        ("modes", "点击 ChatGPT 模式没有反应怎么办？", "刷新配置"),
        ("credentials", "云端视觉已配置，为什么还不能切换 ChatGPT 模式？", "独立"),
        ("credentials", "云端密钥已配置却提示解密失败怎么办？", "model-secrets.key"),
        ("credentials", "OpenAI 密钥能填在 DeepSeek 栏吗？", "拦截"),
        ("guide", "ChatGPT 模式下如何发送指引截图？", "本次"),
        ("scene_models", "选了 GPT 为什么仍然无法识别附件图片？", "附件图片"),
        ("scene_models", "怎么把部分场景改回 DeepSeek？", "下拉"),
        ("scene_models", "如何全部切回 ChatGPT？", "确认重置"),
        ("scene_models", "ChatGPT 模式默认使用哪些模型？", "GPT-6 Luna"),
        ("scene_models", "全部切回 ChatGPT 和应用推荐搭配有什么区别？", "DeepSeek Flash"),
        ("scene_models", "如何应用推荐搭配？", "确认应用"),
        ("scene_models", "推荐搭配中哪些场景会用 DeepSeek Flash？", "小卡对话和首页意图识别"),
        ("scene_models", "为什么无法应用推荐搭配？", "DeepSeek"),
        ("scene_models", "哪些场景用 Luna、Terra 和 Sol？", "GPT-6.2 Sol"),
        ("model_evaluation", "如何开始模型对比评测？", "确认评测"),
        ("model_evaluation", "评测会读取真实需求或切换团队模型吗？", "不会读取"),
        ("costs", "OpenAI 费用怎么估算？", "配置汇率"),
        ("credentials", "怎么获取 OpenAI API Key？", "Create new secret key"),
        ("credentials", "ChatGPT 订阅能抵扣 API 费用吗？", "单独计费"),
        ("rd_directory", "关闭「纳入统计」会影响项目总数吗？", "项目总数和原单不变"),
        ("inline_images", "验收标准为空为什么暂停？", "资料范围"),
        ("selection", "为什么新增4却只勾选了1？", "全列表本次只勾选了 1 个测试点"),
        ("case_expectations", "怎么预览生效预期？", "优先匹配项目"),
        ("prd_editor", "现行 PRD 版本冲突怎么办？", "合并保存"),
        ("credentials", "清除云端密钥后会重新使用旧密钥吗？", "不会自动启用"),
        ("cloud_retry", "已有部分草稿，怎么只补生成剩余测试点？", "继续生成剩余测试点"),
        ("rd_project_tracking", "交付项目怎么算逾期？", "北京时间"),
        ("rd_execution", "执行总览的进度怎么算？", "已完成任务数"),
        ("rd_dashboard", "怎么打开跨项目研发大盘？", "研发管理"),
        ("rd_risk", "版本发布风险评估会自动发版吗？", "指定发版人"),
        ("rd_patrol", "数字员工巡检发现的问题在哪里决策？", "我的待办"),
        ("rd_matrix", "怎么用需求跟踪矩阵查任务？", "研发需求"),
        ("rd_track_plan", "怎么提前跟踪测试计划？", "平台测试权限"),
        ("rd_testing", "测试总览在哪里看？", "测试总览"),
        ("rd_qa", "迭代 Bug 关闭后还要提交测试结果吗？", "仍要提交测试结果"),
        ("rd_progress", "怎么按迭代 Bug 编号反查版本？", "回归人"),
        ("case_import", "怎么导入禅道用例？", "确认导入"),
        ("case_steps", "在线评审时怎么看步骤附件？", "只读"),
        ("case_steps", "分步执行怎么查看附件？", "分步执行"),
        ("case_steps", "步骤附件能预览 PDF 和 Excel 吗？", "文字摘录"),
        ("case_reviews", "评审单关闭后还能看附件吗？", "仍可查看步骤附件"),
        ("test_plans", "测试计划中能修改步骤附件吗？", "仅供查看"),
        ("case_steps", "局域网里复制附件链接失败怎么办？", "手动复制"),
        ("case_steps", "为什么打不开同事发的附件链接？", "测试权限"),
        ("scenes", "并发锁座和阶梯退票怎么聚合？", "不同场次"),
        ("impact", "票务变更影响会暂缓哪些检查？", "异常或边界"),
        ("case_import", "无编号导入会覆盖定制预期吗？", "冲突时整行跳过"),
        ("case_import", "导入换文件后为什么要重新预览？", "原预览立即失效"),
        ("duplicates", "不同环境的用例查重会建议复用吗？", "适用环境未完全覆盖"),
        ("case_reviews", "评审单关闭后如何修改结论？", "重新开启"),
        ("case_reviews", "重新导入用例后要复审吗？", "产生新修订"),
        ("test_plans", "移出测试计划后还能看执行历史吗？", "已移出计划"),
        ("execution_center", "哪些用例能自动执行？", "次卡转赠"),
        ("execution_center", "本地执行器的配对码过期了怎么办？", "10 分钟"),
        ("execution_center", "没有计划怎么演练次卡转赠？", "无需在自己电脑上配对"),
        ("execution_center", "确认执行结果会自动同步原计划吗？", "默认不写回计划"),
        ("execution_center", "模拟成功可以算实测通过吗？", "模拟不能同步或提缺陷"),
        ("execution_center", "为什么执行进度已经满了，实际验证覆盖率还没满？", "本批全部用例"),
        ("execution_evidence", "可以直接把失败结果提交给禅道吗？", "人工确认"),
        ("execution_evidence", "修复后怎么复测原用例？", "修复版本"),
        ("execution_center", "不同批次的结果在哪里汇总？", "测试看板"),
        ("execution_evidence", "通过的记录可以沉淀成什么？", "测试资产"),
        ("execution_dashboard", "同一条用例执行了几次，看板怎么算？", "同一修订"),
        ("execution_dashboard", "看板的实际验证覆盖率和批次为什么不一样？", "当前计划"),
        ("execution_dashboard", "没有测试计划的演练能出报告吗？", "不能生成"),
        ("execution_dashboard", "重新建了同编号的计划，为什么没有原来的结果？", "不继承"),
        ("execution_dashboard", "模拟通过能消除原来的失败吗？", "原失败"),
        ("execution_dashboard", "复测通过后为什么还能看到失败？", "最新复测"),
        ("execution_reports", "签核测试报告就能发版吗？", "指定发版人"),
        ("execution_reports", "填完剩余风险和发布建议，为什么还不能签核？", "我已核对执行证据和剩余风险"),
        ("execution_reports", "为什么不能选择建议发布？", "有条件发布"),
        ("execution_reports", "签核时提示结果变化怎么办？", "重新生成"),
        ("execution_reports", "复测以后怎么查签核时的结果？", "历史"),
        ("execution_reports", "怎么下载带截图的报告？", "同时"),
        ("execution_reports", "怎么下载带截图的报告？", "下载报告和证据"),
        ("execution_reports", "下载的测试报告怎么离线查看？", "report.html"),
        ("execution_reports", "测试报告证据包太大怎么办？", "100 MiB"),
        ("roles", "导出测试报告证据包需要开哪些权限？", "「下载原件」和「导出用例」"),
        ("execution_reports", "怎么把测试报告归档到飞书？", "确认上传"),
        ("execution_reports", "飞书回执不明时要重新上传吗？", "重新核验"),
        ("execution_assets", "手工通过的用例能沉淀脚本吗？", "浏览器实测"),
        ("execution_assets", "测试资产审核通过后修改了怎么办？", "重新审核"),
        ("execution_assets", "本地 AI 建议会直接替换我的规则草稿吗？", "保留原文"),
        ("execution_assets", "怎么查看资产对应的实际执行记录？", "来源证据"),
        ("execution_assets", "为什么没有再次沉淀的按钮？", "一份"),
        ("execution_assets", "审核通过的转赠脚本在哪里运行？", "查看 Playwright 启动脚本"),
        ("execution_assets", "复用脚本会直接提交转赠吗？", "配对"),
        ("test_plans", "测试计划没填版本怎么按版本统计？", "未指定版本"),
        ("match", "保存并重新匹配是干嘛的？", "按新内容再找候选用例"),
        ("quality", "质量提示里的预期数值是什么意思？", "UUID"),
        ("disabled", "待确认0为什么确认测试点（20）还是灰色的？", "本次勾选数"),
        ("rd_product", "关联本地资料也要新建交付项目吗？", "工作空间"),
        ("simple_workspace", "清空浏览器记忆也会删除文件索引吗？", "解除授权"),
        ("home_files", "每次都要重新上传本机文档吗？", "工作空间"),
        ("product_workspace", "怎么为订单管理绑定多个本地文件夹？", "添加文件夹"),
        ("product_workspace", "同一个产品的其他成员能看到我的本地文件吗？", "解除授权"),
        ("product_workspace", "本地文件变化后怎么查影响范围？", "已查阅"),
        ("product_workspace", "工作空间会自动上传文件给模型吗？", "确认发送"),
        ("navigation", "工具下载在哪里？", "个人设置 → 工具下载"),
        ("yuque", "在哪里下载语雀助手？", "个人设置 → 工具下载"),
        ("home_local", "在哪里下载本地助手？", "个人设置 → 工具下载"),
        ("product_workspace", "产品工作空间的本地助手在哪里下载？", "个人设置 → 工具下载"),
        ("home_local", "每次查本地资料都要确认吗？", "持续授权"),
        ("home_local", "本地助手怎么升级并保留绑定？", "更新并保留内网绑定"),
        ("home_local", "怎么更新本地助手？", "一键更新"),
        ("home_local", "本地助手更新失败怎么办？", "恢复原版"),
        ("product_workspace", "产品工作空间的助手可以一键更新吗？", "自动重启并重连"),
        ("product_workspace", "怎么取消持续授权？", "改为每次确认"),
        ("product_workspace", "换浏览器还可以自动读取本地资料吗？", "换浏览器"),
        ("home_local", "公司局域网 HTTP 怎么连接本地助手？", "从剪贴板绑定"),
        ("home_local", "怎么查看和解绑我的电脑？", "设备管理"),
        ("product_workspace", "产品工作空间如何绑定内网设备？", "确认绑定"),
        ("product_workspace", "内网助手会自动上传文件吗？", "检索词经工作台转发"),
        ("product_workspace", "本地助手连接不上怎么办？", "检查连接"),
        ("product_workspace", "Windows 和 Mac 如何安装本地助手？", "随登录启动"),
        ("home_local", "安装本地助手后还要输入命令吗？", "无需命令"),
        ("home_local", "怎么取消连接后继续添加文件？", "取消继续"),
        ("product_workspace", "为什么首页优先查本机？", "优先查本机"),
        ("product_workspace", "怎么找回上次的本地查询？", "最近查询"),
        ("product_workspace", "如何清除本机索引？", "确认解除"),
        ("product_workspace", "已移出团队，如何清理本机缓存？", "所有工作空间"),
        ("product_workspace", "还没选产品，怎么从首页查本机资料？", "选择产品"),
        ("product_workspace", "工作空间记住来源后会一直用旧版吗？", "最新"),
        ("product_workspace", "清空查询会删除常用资料吗？", "取消记忆"),
        ("product_workspace", "本地文件变化后怎么查影响范围？", "本机资料"),
        ("product_workspace", "本地文件变化后怎么查影响范围？", "500 条"),
        ("product_workspace", "工作空间会自动上传文件给模型吗？", "服务器"),
        ("rd_product", "新建产品怎么开启两人协作？", "所有初始模块"),
        ("rd_iteration", "新建迭代必须先建版本吗？", "暂不关联版本"),
        ("figma", "怎么在 PRD 里插入 Figma 设计稿？", "插入快照"),
        ("figma", "Figma 链接没有节点怎么办？", "读取画框"),
        ("figma", "Figma 改稿后 PRD 会自动更新吗？", "历史版本"),
        ("figma", "禅道任务里的 Figma 链接会自动读取吗？", "确认读取关联任务"),
        ("figma", "知识中心怎么导入 Figma？", "通过地址上传"),
        ("figma", "Figma 读取失败怎么办？", "429"),
        ("rd_review", "研发需求怎么关联 PRD 评审版本？", "添加版本"),
        ("rd_review", "一次评审能关联几篇 PRD？", "10 篇"),
        ("rd_review", "在哪里看历次评审的技术设计？", "历次评审"),
        ("rd_review", "没有权限看评审资料怎么办？", "退回"),
        ("rd_review", "送审前怎么对比生效版？", "添加版本"),
        ("rd_review", "历次评审里的对比生效版以哪一版为准？", "打开对比时"),
        ("rd_review", "对比生效版能看出 Figma 画面变化吗？", "像素"),
        ("rd_review", "为什么不能对比生效版？", "全部 PRD"),
        ("rd_review", "为什么不能对比生效版？", "撤回"),
        ("prd_publish", "PRD 评审通过后会自动同步到 AI 知识库吗？", "产品评审"),
        ("prd_publish", "评审中又保存了新版 PRD，小卡会用哪一版？", "第 8 版"),
        ("prd_publish", "旧版 PRD 归档后在哪里查看？", "历次评审"),
        ("prd_publish", "已发布的 PRD 标为已废弃后，小卡还能引用吗？", "撤回该知识来源"),
        ("prd_publish", "在 PRD 里问问小卡时，为什么提示引用的知识或授权已变更？", "重新提问"),
        ("prd_publish", "产品评审同步失败了怎么办？", "重试"),
        ("prd_publish", "已经发布过新版，还能通过旧版的产品评审吗？", "退回"),
        ("prd_publish", "技术评审退回会撤销已同步的 PRD 吗？", "不会撤销"),
        ("prd_publish", "怎么确认哪一版 PRD 正在生效？", "AI 知识库生效中"),
        ("prd_publish", "如何避免小卡引用过期的业务规则？", "其他"),
        ("prd_publish", "如何避免小卡引用过期的业务规则？", "只引用"),
        ("prd_publish", "为什么已评审的 PRD 不能手动同步？", "手动同步"),
        ("prd_publish", "以前通过评审的 PRD 会补发到知识库吗？", "不会补发"),
        ("prd_publish", "已撤回的 PRD 怎样恢复评审版授权？", "确认恢复授权"),
        ("prd_publish", "如何恢复已归档的 PRD 旧版规则？", "恢复至编辑区"),
        ("archive_purify", "归档编辑为 PRD 后，小卡还会引用归档原文吗？", "撤回"),
        ("archive_purify", "PRD 评审后找不到原归档，怎样回查？", "显示已废弃文档"),
        ("prd_publish", "评审提示同一知识来源关联多篇文档怎么办？", "管理员"),
        ("prd_publish", "PRD 智能评审会自动发布到 AI 知识库吗？", "确认通过"),
        ("figma", "怎么让其他模块引用 PRD 中的 Figma 画框？", "重新送审"),
        ("product", "为什么 PRD 评审通过了，产品助手还是搜不到？", "不会自动"),
        ("rd_story", "只填 PRD 链接还能提交产品评审吗？", "不会同步"),
        ("rd_delegate", "委派小卡会再次发布 PRD 吗？", "不会再次发布"),
        ("knowledge", "小卡检索知识库时还会引用已归档的 PRD 旧版吗？", "旧版"),
        ("rd_delegate", "如何从研发需求直接委派小卡？", "委派小卡分析测试点并生成覆盖矩阵"),
        ("rd_delegate", "为什么不能从研发需求委派小卡？", "平台测试权限"),
        ("rd_delegate", "重复委派同一轮评审会新建任务吗？", "原任务"),
        ("rd_review", "关联的 PRD 版本过期了怎么办？", "刷新版本"),
        ("rd_delegate", "评审后委派小卡遇到待澄清怎么办？", "保存并重新匹配"),
        ("rd_delegate", "研发需求的 Figma 快照怎么参与分析？", "本地 OCR"),
        ("rd_delegate", "Figma 里有文字，为什么测试点还要确认？", "默认待确认"),
        ("decision", "研发管理委派后为什么没有决策卡？", "直接生成覆盖矩阵"),
        ("rd_delegate", "删除小卡任务后能重新委派吗？", "重新委派"),
        ("rd_delegate", "退出项目后还能查看原任务吗？", "失去"),
        ("rd_delegate", "研发需求委派后在哪里看矩阵和定位测试点？", "本轮测试覆盖矩阵"),
        ("rd_delegate", "评审后委派小卡会自动生成用例吗？", "自动生成用例草稿并自检"),
        ("rd_delegate", "如何开启评审通过后自动委派？", "确认开启"),
        ("rd_delegate", "自动委派会读取个人长期记忆吗？", "不读取个人长期记忆"),
        ("rd_delegate", "同一团队能让两位测试负责人自动接单吗？", "每个团队限一人"),
        ("rd_delegate", "自动委派未入队怎么办？", "手动委派"),
        ("rd_delegate", "关闭自动委派会取消已有任务吗？", "已提交的任务继续"),
        ("rd_delegate", "自动委派后还要人工审核吗？", "人工审核并采纳"),
        ("trace", "如何查看内部研发需求的执行追踪？", "SR-123"),
        ("trace", "内部研发需求追踪能看到模型回答吗？", "不展示评审正文"),
        ("figma", "Figma 原型链接会自动生成快照吗？", "仅插入链接"),
        ("prd_editor", "为什么不能删除已评审的 PRD？", "评审记录"),
        ("prd_editor", "启用对象存储后，PRD 历史插图要重新上传吗？", "无需重新上传"),
        ("prd_editor", "PRD 评论怎么附图？", "上传评论图片"),
        ("prd_files", "归档编辑为 PRD 后，原来的配图会被移走吗？", "归档原件"),
        ("figma", "启用对象存储后，旧的 Figma 快照会跟着原稿更新吗？", "不会替换"),
        ("rating", "改用对象存储后谁能看任务评价截图？", "仅本人和管理员"),
        ("feedback", "提意见的截图可以直接分享存储链接吗？", "仅本人及管理员"),
        ("image_storage", "哪些图片会保存到对象存储？", "评论图"),
        ("image_storage", "历史图片迁移到 OSS 后还要重新上传吗？", "无需重新上传"),
        ("image_storage", "怎么确认旧文件都完整迁到了对象存储？", "SHA-256"),
        ("image_storage", "附件迁移后，原链接和权限会变吗？", "原链接"),
        ("image_storage", "迁移会下载归档里的外部图片吗？", "不下载外部图片"),
        ("image_storage", "只有归档正文，迁移后能恢复原来的 Word 文件吗？", "无法还原"),
        ("archive_purify", "归档原件迁移后在哪里看配图？", "图文预览"),
        ("archive_purify", "历史文档里的图片不显示怎么办？", "提供原图"),
        ("image_storage", "语雀归档里扩展名是 .bin 的图片能恢复吗？", "校验"),
        ("image_storage", "外部网址和转义的 HTML 示例算缺图吗？", "不计入本地缺图"),
        ("case_steps", "步骤附件迁移后还要重新分享链接吗？", "沿用原链接"),
        ("files", "任务附件迁移后需要重新上传吗？", "无需重新上传"),
        ("image_storage", "Mermaid 流程图也会存到对象存储吗？", "源码仍随正文保存"),
        ("image_storage", "提示「图片存储暂不可用，图片未保存」该怎么办？", "联系管理员"),
        ("image_storage", "对象存储不可用时，图片会改存数据库吗？", "不会自动改存数据库"),
        ("matrix", "范围审核里的矩阵和已完成任务有什么区别？", "正式用例"),
        ("required_coverage", "资料已分析 2/2，为什么必测要求只覆盖 2/3？", "剩余次数不变"),
        ("required_coverage", "漏掉一条必测要求，怎么补录再继续？", "保存并重新匹配"),
        ("required_coverage", "必测要求都覆盖了就算测试通过吗？", "人工审核"),
        ("required_coverage", "勾选了对应测试点，为什么仍有必测要求未覆盖？", "上次保存结果"),
        ("required_coverage", "验收资料已变化，还能提交原来的范围吗？", "重新读取"),
        ("required_coverage", "单条验收要求太长，为什么不能补录？", "拆成独立条款"),
        ("required_coverage", "测试点的意思一样，为什么必测要求还显示缺项？", "改写"),
        ("batch", "用例生成还有几步，待分析分段怎么看原文？", "查看原文"),
        ("delegate", "禅道委派缺少必测要求怎么办？", "我的待办"),
        ("rd_delegate", "双审通过后小卡为什么还要核对必测要求？", "补录此条"),
        ("rd_delegate", "评审版变了，能沿用上次的资料核对吗？", "重新评审"),
        ("delegate", "禅道委派没有列出验收要求，怎么继续？", "核对已有结果"),
        ("batch", "续批失败，为什么进度没有增加？", "缩小批次重试"),
        ("required_coverage", "小卡用本地规则提取了测试点，怎么继续？", "核对已有结果"),
        ("disabled", "为什么核对已有结果后还不能生成用例？", "必测要求"),
        ("review", "模型自检不可用，还能采纳吗？", "人工复核全部草稿"),
        ("review", "确认已核对自检问题会入库吗？", "不会入库"),
        ("assist", "为什么不能勾选「获取公司代码辅助设计」？", "代码库对接中。"),
        ("assist", "辅助设计会读取公司代码吗？", "不会读取代码仓库"),
        ("assist", "自己测试时怎么使用公司知识库辅助设计？", "已授权 AI 使用"),
        ("assist", "勾选公司知识库辅助设计后为什么没有匹配资料？", "已发布"),
        ("assist", "参考公司用例库有什么用？", "默认勾选"),
        ("assist", "重试时可以更换辅助设计资料吗？", "不再使用"),
        ("assist", "没勾选知识库还能查找产品规则吗？", "查找产品规则"),
        ("business_rules", "自己测试时勾选公司知识库能引用独立的已批准设计吗？", "均不引用"),
        ("grant", "自己测试时勾选的公司知识库会沿用到委派吗？", "单独勾选"),
    ]:
        entry = next((q for q in guide.BY_ID[key]["questions"] if q["text"] == prompt), None)
        assert entry is not None, f"{key} 章节缺少常见问题「{prompt}」"
        assert expected in " ".join(entry["answer"]), (key, prompt, expected)


def test_design_assist_guide():
    assert {"grant", "doc_access", "business_rules"} <= set(guide.BY_ID["assist"]["related"])
    assert "assist" in guide.BY_ID["grant"]["related"]
    for key in ("assist", "grant", "business_rules"):
        chapter = guide.manual().split(f'<a id="{key}"></a>')[1].split('<a id="')[0]
        assert "模拟" not in chapter and "内置样例" not in chapter
    assert guide.direct_match("任务 #4482 的辅助设计用了哪些公司知识库资料？") is None


def test_image_storage_guide():
    article = guide.BY_ID["image_storage"]
    for key in ("prd_editor", "prd_files", "figma", "feedback", "rating", "archive_purify", "files", "case_steps", "product"):
        assert "image_storage" in guide.BY_ID[key]["related"]
        assert key in article["related"]
    exported = guide.manual().split('<a id="image_storage"></a>')[1].split('<a id="')[0]
    for text in ("无需配置", "流程图", "Figma", "归档原件", "任务附件", "不会自动迁移",
                 "存储链接", "联系管理员", "不会自动改存数据库", "用例附件", "原链接", "查看权限",
                 "SHA-256", "回退", "未迁移", "不下载外部图片", ".bin", "PNG", "维护人员", "二进制"):
        assert text in guide.excerpt(article) and text in exported
    for question in ("帮我把历史图片迁移到对象存储", "任务 #28 的评价截图为什么打不开？",
                     "帮我迁移对象存储图片", "把普通附件迁移到 OSS", "帮我修复归档 #23 的图片", "本次归档迁移成功了多少个？"):
        assert guide.direct_match(question) is None


def test_delivery_navigation_and_screenshot_context(client, monkeypatch):
    """A long screenshot question must retain the selected workflow and other chapter titles."""
    sections = {a["id"] for a in guide.ARTICLES if a["group"] == "研发管理与交付"}
    assert sections and sections <= set(guide.BY_ID["navigation"]["related"])
    assert all(guide.BY_ID[k]["title"] in guide.manual() for k in sections)
    assert guide.direct_match("帮我把本地文件发送给 AI") is None
    assert guide.direct_match("帮我搜索工作空间里订单退款的代码") is None
    assert guide.direct_match("帮我关闭研发管理中的 Bug #891") is None
    assert guide.direct_match("把迭代 #123 关联到版本 V1.0") is None
    assert guide.direct_match("帮我决定巡检待办 #123") is None
    assert guide.direct_match("版本 V8.4.6 今天能否发版？") is None
    assert guide.direct_match("帮我把交付项目 #23 改为已关闭") is None
    assert guide.direct_match("执行总览里迭代 #56 延期了几天？") is None
    assert guide.direct_match("测试总览中需求 #123 的测试计划通过了吗？") is None
    assert guide.direct_match("我的产品有多少个未关闭的 Bug？") is None
    assert guide.direct_match("研发管理能自动部署到生产环境吗？") is None
    sent = []

    def respond(payload):
        message = payload["messages"][-1]
        assert message.get("images")
        sent.append(json.loads(message["content"]))
        return {"message": {"content": json.dumps({"answer": "核对迭代 Bug。", "sources": ["rd_qa"]})}}

    monkeypatch.setattr(ollama, "_send", respond)
    monkeypatch.setattr(settings, "LOCAL_CHAT_MODEL", "test-local")
    monkeypatch.setattr(settings, "LOCAL_CHAT_CONTEXT", 16384)
    question = "为什么无法提交测试结果？".ljust(2000, "。")
    for mode in ("local", "hybrid"):
        item = client.post("/api/guide/ask", files=screenshot(), headers={"X-AI-Mode": mode},
                           data={"article_id": "rd_qa", "question": question}).json()
        assert item["route"] == "model" and item["sources"][0]["id"] == "rd_qa"
        prompt = sent[-1]
        assert prompt["question"] == question and prompt["current_chapter"] == "rd_qa"
        assert all(step in prompt["manual"]["rd_qa"] for step in guide.BY_ID["rd_qa"]["steps"])
        assert all(guide.BY_ID[k]["title"] in prompt["manual"][k] for k in sections)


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
                   ("测试点覆盖矩阵","matrix"), ("确认按钮是灰色的","disabled"), ("保存并重新分配","match"),
                   ("怎么一键删除演示数据？", "demo_workspace")]:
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
        if mode == "cloud":
            denied = client.post("/api/guide/ask", files=screenshot(), headers={"X-AI-Mode":mode})
            assert denied.status_code == 422 and not requests and "授权" in denied.text
        reply = client.post("/api/guide/ask", files=screenshot(), headers={"X-AI-Mode":mode},
                            data={"allow_cloud_image":"true"} if mode == "cloud" else {})
        assert reply.status_code == 200 and "no-store" in reply.headers["cache-control"]
        assert reply.json()["fallback"] == (mode != "cloud")
        assert len(requests) == int(mode == "cloud")
    assert requests[0]["model"] == settings.VISION_MODEL
    assert requests[0]["messages"][-1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    monkeypatch.setattr(settings, "AI_ALLOW_CLOUD_DATA", False)
    fallback = client.post("/api/guide/ask", files=screenshot(), headers={"X-AI-Mode":"cloud"},
                           data={"allow_cloud_image":"true"})
    assert fallback.json()["fallback"] and len(requests) == 1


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
        ("怎么一键删除演示数据？", "demo_workspace"),
        ("怎么查看安全事件？", "ai_security"),
        ("如何修改文档密级？", "knowledge_access"),
        ("如何查看常见问题？", "guide"),
        ("怎么切换到 AI Native 风格？", "navigation"),
        ("首页输入框会按岗位显示提示吗？", "routing"),
        ("个人设置在哪？", "navigation"),
        ("我的工作台在哪里？", "navigation"),
        ("怎么打开全部功能？", "simple_workspace"),
        ("在哪里查看我的记忆？", "simple_workspace"),
        ("平台管理有哪些功能？", "admin"),
        ("如何打开用户与角色？", "roles"),
        ("用户管理在哪里？", "roles"),
        ("角色管理怎么打开？", "roles"),
        ("AI 服务里的模型配置在哪？", "modes"),
        ("如何打开 AI 使用分析？", "ai_usage"),
        ("用户反馈在哪里看？", "ai_usage"),
        ("如何进入 AI 调用与反馈？", "ai_usage"),
        ("怎么查反馈与采纳率？", "ai_usage"),
        ("如何查看意见管理？", "feedback"),
        ("在平台管理怎么查 Token 消耗？", "ai_usage"),
        ("Token 消耗在哪里看？", "ai_usage"),
        ("分批分析的 Token 消耗如何计算？", "usage"),
        ("Agent 管理在哪？", "admin"),
        ("怎么查看操作日志？", "undo"),
        ("首页怎么同时提交多个测试问题？", "tabs"),
        ("首页怎么同时提交多个任务？", "tabs"),
        ("首页工作侧栏如何展开？", "work_sidebar"),
        ("首页更多操作在哪里？", "navigation"),
        ("首页怎么打开需求池？", "pool"),
        ("首页查研发进度在哪里？", "desk_assistant"),
        ("首页工作侧栏怎么查看更早的任务？", "work_sidebar"),
        ("怎么查看首页历史对话？", "work_sidebar"),
        ("怎么在首页手动指定技能？", "work_skills"),
        ("如何关闭技能的智能推荐？", "work_skills"),
        ("怎么用以此新建复用方法？", "work_sidebar"),
        ("首页新任务怎么查看推荐参考？", "context_suggestions"),
        ("如何取消复用当前任务参考？", "context_suggestions"),
        ("任务上下文保留多久？", "context_policy"),
        ("如何调整活跃天数和完整历史天数？", "context_policy"),
        ("如何同时给多个小卡派活？", "delegate"),
        ("如何委派任务？", "delegate"),
        ("数字员工都忙时会自动排队吗？", "delegate"),
        ("首页怎么查看自己的任务和委派任务？", "queue"),
        ("自己测试和委派的进度在哪里看？", "queue"),
        ("临时提问能关闭页面吗？", "tabs"),
        ("自己测试后如何确认资料？", "delegate"),
        ("确认读取关联任务（12）一直转圈怎么办？", "task_read"),
        ("关联研发任务读取失败了，能单独重试吗？", "task_read"),
        ("禅道提示您访问的站点正在加载，请稍后！", "task_read"),
        ("关联任务失败了，怎么批量重试？", "task_read"),
        ("任务正文已保存，部分正文图片未读全，请核对原文", "task_read"),
        ("怎么自动分配空闲小卡？", "delegate"),
        ("首页在哪里看进行中和排队中的任务？", "queue"),
        ("怎么查看排队原因和等待时间？", "queue"),
        ("启用对象存储后旧图片还能看吗？", "image_storage"),
        ("附件迁移到 OSS 后原链接还能用吗？", "image_storage"),
        ("历史图片迁移后需要重新上传吗？", "image_storage"),
        ("归档原件迁移后在哪里看配图？", "archive_purify"),
        ("历史文档里的图片不显示怎么办？", "archive_purify"),
        ("语雀归档里扩展名是 .bin 的图片能恢复吗？", "image_storage"),
        ("步骤附件迁移后还要重新分享链接吗？", "case_steps"),
        ("任务附件迁移后需要重新上传吗？", "files"),
        ("PRD 图片保存失败怎么办？", "image_storage"),
        ("图片存储暂不可用，请稍后重试或联系管理员", "image_storage"),
        ("图片存储暂不可用，图片未保存，请稍后重试或联系管理员", "image_storage"),
        ("任务评价截图打不开怎么办？", "image_storage"),
        ("提意见的截图上传失败怎么办？", "image_storage"),
        ("如何开启跨角色协作？", "collaboration"),
        ("在工作台怎么打开需求全景？", "story_desk"),
        ("需求全景能用禅道编号查吗？", "story_desk"),
        ("如何关联本地需求和禅道需求？", "story_links"),
        ("如何查看 PRD 变更影响？", "story_impact"),
        ("如何处理我的复核待办？", "story_checks"),
        ("怎么查看巡检的执行与复核？", "risk_followup"),
        ("协作任务如何提交结果？", "collaboration"),
        ("逾期任务怎么自动催办？", "collaboration"),
        ("研发管理里怎么新建产品？", "rd_product"),
        ("我的产品在哪里？", "rd_product"),
        ("首页我的项目里怎么添加本地文件夹？", "home_local"),
        ("我的项目里面没看到可以添加本地文件或者文件目录？", "home_local"),
        ("每次查本地资料都要确认吗？", "home_local"),
        ("怎么取消持续授权？", "product_workspace"),
        ("工具下载在哪里？", "navigation"),
        ("在哪里下载语雀助手？", "yuque"),
        ("在哪里下载本地助手？", "home_local"),
        ("怎么更新本地助手？", "home_local"),
        ("产品工作空间的助手可以一键更新吗？", "product_workspace"),
        ("我的项目如何开启自动检索？", "home_local"),
        ("个人项目能添加本机目录吗？", "home_local"),
        ("我的项目如何绑定多个本地文件？", "home_local"),
        ("个人项目怎么自动检索本地资料？", "home_local"),
        ("首页对话如何右键重命名？", "work_sidebar"),
        ("工作侧栏里如何置顶对话？", "work_sidebar"),
        ("如何在我的产品里添加本地文件夹？", "product_workspace"),
        ("怎么在产品工作空间搜索本地文件？", "product_workspace"),
        ("如何解除本地目录授权？", "product_workspace"),
        ("如何启动本地助手？", "product_workspace"),
        ("工作空间怎么查看文件变化？", "product_workspace"),
        ("如何在工作空间记住来源？", "product_workspace"),
        ("工作空间的常用资料怎么取消记忆？", "product_workspace"),
        ("如何进入研发管理？", "rd_product"),
        ("怎么查看迭代看板？", "rd_overview"),
        ("版本发布入口在哪里？", "rd_overview"),
        ("创建产品需要什么权限？", "rd_product"),
        ("创建产品时提示重名怎么办？", "rd_product"),
        ("如何从目录选择产品？", "rd_product"),
        ("怎么编辑产品团队？", "rd_product"),
        ("如何进入产品概览？", "rd_product"),
        ("研发管理里为什么看不到产品知识库？", "rd_product"),
        ("为什么看不到产品知识库？", "rule_search"),
        ("怎么查看产品路线图？", "rd_progress"),
        ("产品待开发数字怎么统计？", "rd_overview"),
        ("产品待开发包括哪些状态？", "rd_overview"),
        ("当前迭代怎么选取？", "rd_overview"),
        ("如何修改需求来源？", "rd_request"),
        ("产品和项目有什么区别？", "rd_project"),
        ("产品研发必须先建项目吗？", "rd_project"),
        ("项目交付和我的产品有什么区别？", "rd_project"),
        ("交付项目如何更新 UAT 验收记录？", "rd_project"),
        ("如何新建交付项目？", "rd_project"),
        ("一个交付项目能关联多个产品吗？", "rd_project"),
        ("如何创建项目？", "rd_project"),
        ("研发管理里的项目是什么概念？", "rd_project"),
        ("新建项目时怎么从下拉框选择所属产品？", "rd_project"),
        ("为什么有研发角色却看不到研发项目？", "rd_project"),
        ("产品升级每次都要新建项目吗？", "rd_project"),
        ("如何直接在已有产品上新建版本？", "rd_iteration"),
        ("新建迭代必须先建版本吗？", "rd_iteration"),
        ("没有版本能创建迭代吗？", "rd_iteration"),
        ("怎么给迭代换版本？", "rd_iteration"),
        ("迭代已完成还能关联版本吗？", "rd_iteration"),
        ("研发管理里怎么直接新建迭代？", "rd_iteration"),
        ("如何给迭代关联版本？", "rd_iteration"),
        ("怎么调整版本或解除关联？", "rd_iteration"),
        ("研发需求如何做迭代排期？", "rd_iteration"),
        ("待关联版本是什么意思？", "rd_iteration"),
        ("第一次创建版本需要新建项目吗？", "rd_iteration"),
        ("首次建版怎么开启两人协作？", "rd_iteration"),
        ("产品和研发两个人怎么从新建版本走到发版？", "rd_iteration"),
        ("已有项目怎么给两个账号分配岗位？", "rd_project"),
        ("不关联测试计划也能提交测试结果吗？", "rd_qa"),
        ("为什么有发版岗位却不能发布版本？", "rd_release"),
        ("如何给账号设置产品和研发角色？", "roles"),
        ("流程与规范在哪里？", "rd_rules"),
        ("订单管理怎么直接升级版本，不新建项目？", "rd_product"),
        ("产品的回归清单为什么项目列是空的？", "rd_release"),
        ("怎么筛选我参与的逾期交付项目？", "rd_project_tracking"),
        ("交付项目怎么算逾期？", "rd_project_tracking"),
        ("怎么在执行总览查看迭代工时？", "rd_execution"),
        ("怎么打开跨项目研发大盘？", "rd_dashboard"),
        ("跨项目研发大盘能看到哪些团队？", "rd_dashboard"),
        ("版本发布风险评估会自动发版吗？", "rd_risk"),
        ("发布风险评估如何判断受阻？", "rd_risk"),
        ("如何登记验收依据？", "story_checks"),
        ("如何从验收依据打开小卡任务？", "story_checks"),
        ("验收依据失效后怎么处理？", "story_checks"),
        ("没有测试计划怎么登记人工核验？", "story_checks"),
        ("发布风险评估怎么统计验收依据？", "rd_risk"),
        ("巡检什么时候提醒发版人补验收依据？", "rd_patrol"),
        ("版本发布什么时候要填例外理由？", "rd_release"),
        ("发布版本时提示验收依据已变化怎么办？", "rd_release"),
        ("数字员工巡检发现的问题在哪里决策？", "rd_patrol"),
        ("数字员工自动巡检什么时候执行？", "rd_patrol"),
        ("执行总览的进度怎么算？", "rd_execution"),
        ("怎么用需求跟踪矩阵查任务？", "rd_matrix"),
        ("需求跟踪矩阵怎么导出 CSV？", "rd_matrix"),
        ("测试总览的计划结果怎么算？", "rd_testing"),
        ("怎么提前跟踪测试计划？", "rd_track_plan"),
        ("测试计划正式绑定后能换一个吗？", "rd_track_plan"),
        ("测试总览在哪里看？", "rd_testing"),
        ("如何核对禅道名单？", "rd_directory"),
        ("待指派怎么查看还没拆的岗位？", "rd_dispatch"),
        ("月度 Bug 怎么统计？", "rd_month"),
        ("如何查看版本记录？", "rd_progress"),
        ("怎么关联已有研发需求？", "rd_story"),
        ("工单超期怎么筛选？", "rd_request"),
        ("分流总览看什么？", "rd_focus"),
        ("报表怎么导出？", "rd_load"),
        ("怎么提工单？", "rd_request"),
        ("怎么处理工单？", "rd_request"),
        ("怎么拆分用户需求？", "rd_story"),
        ("怎么创建迭代？", "rd_iteration"),
        ("UI 任务如何确认？", "rd_task"),
        ("为什么测试不能启动？", "rd_qa"),
        ("为什么测试计划无法删除？", "test_plans"),
        ("怎么提交生产 Bug？", "rd_bug"),
        ("线上 Bug 怎么关闭？", "rd_verify"),
        ("修复人可以自己验证吗？", "rd_verify"),
        ("非生产 Bug 要发版吗？", "rd_verify"),
        ("如何使用 Bug 双周报？", "rd_quality"),
        ("研发管理怎么新建项目并添加成员？", "rd_project"),
        ("研发健康度在哪里看逾期任务？", "rd_focus"),
        ("怎么用协同看板筛选迭代？", "rd_focus"),
        ("每日进度怎么看今日交接？", "rd_focus"),
        ("成员负载里的剩余工时怎么算？", "rd_load"),
        ("怎么导出成员月报 CSV？", "rd_load"),
        ("怎么在需求与工单里提交技术支持工单？", "rd_request"),
        ("公共账号怎么登记用户需求？", "rd_request"),
        ("需求评审超期怎么办？", "rd_request"),
        ("怎么把一条用户需求拆分成多个研发需求？", "rd_story"),
        ("如何关联 PRD 评审版本和 Figma 设计稿？", "rd_review"),
        ("评审资料里怎么对比生效版？", "rd_review"),
        ("提交产品评审前怎么做 AI 预检？", "prd_precheck"),
        ("产品评审后 PRD 怎么自动同步到 AI 知识库？", "prd_publish"),
        ("研发需求怎么一键分析测试点并生成测试覆盖矩阵？", "rd_delegate"),
        ("技术评审退回后怎么办？", "rd_story"),
        ("怎么在产品计划总览查看承诺交付日期？", "rd_iteration"),
        ("如何新建迭代并启动迭代？", "rd_iteration"),
        ("研发任务怎么登记工时？", "rd_task"),
        ("设计师怎么创建 UI 任务？", "rd_task"),
        ("为什么无法提交测试结果？", "rd_qa"),
        ("产品验收不通过怎么退回开发？", "rd_qa"),
        ("在 UAT 发现的迭代 Bug 怎么提交？", "rd_bug"),
        ("Bug 管理怎么转需求或转工单？", "rd_bug"),
        ("线上生产 Bug 无需发版还要验证吗？", "rd_verify"),
        ("Bug 验证失败怎么重新激活？", "rd_verify"),
        ("Bug 双周报的净增怎么算？", "rd_quality"),
        ("待发版怎么导出回归清单？", "rd_release"),
        ("如何完成迭代并发布版本？", "rd_release"),
        ("请问，虚拟数字员工是什么意思？", "worker"),
        ("测试点和测试用例有什么区别", "point"),
        ("什么是测试点覆盖矩阵？", "matrix"),
        ("怎么查看测试点覆盖矩阵？", "matrix"),
        ("资料已分析 2/2，为什么必测要求只覆盖 2/3？", "required_coverage"),
        ("如何补录漏掉的必测要求？", "required_coverage"),
        ("小卡规则回退后如何继续生成用例？", "matrix_recovery"),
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
        ("需求数据直答是什么意思？", "guide"),
        ("在哪里提意见？", "admin"),
        ("怎么开始模型对比评测？", "model_evaluation"),
        ("如何切换 AI 模型？", "modes"),
        ("怎么切换到 ChatGPT 模式？", "modes"),
        ("AI 服务如何一键切换 ChatGPT 模式？", "modes"),
        ("AI 服务的场景模型怎么应用推荐搭配？", "scene_models"),
        ("AI 服务里怎么打开模型对比评测？", "model_evaluation"),
        ("AI 服务怎么改 OpenAI Key？", "credentials"),
        ("在哪里申请 ChatGPT Key？", "credentials"),
        ("如何把场景模型换成 DeepSeek？", "scene_models"),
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
        ("在哪里看我的 AI 调用？", "ai_activity"),
        ("如何查看 AI 的思考过程？", "ai_activity"),
        ("把所有 AI 的思考过程都展示出来", "ai_activity"),
        ("为什么 AI 处理过程显示未上报？", "ai_activity"),
        ("我的 AI 调用怎么展开关联资料？", "ai_activity"),
        ("编写测试用例时怎么查看小卡参考了哪些知识库文档和旧用例？", "job_process"),
        ("怎么查看生成用例的参考资料？", "job_process"),
        ("怎么查看用例生成进度？", "job_process"),
        ("怎么在小卡里只看来源？", "job_process"),
        ("产品问答的 AI 处理过程在哪里看？", "ai_activity"),
        ("为什么小卡一直显示提取测试点？", "job_process"),
        ("如何查看小卡的处理步骤？", "job_process"),
        ("为什么我的 AI 调用没有记录？", "ai_activity"),
        ("提取测试点时怎么看小卡的处理过程？", "job_process"),
        ("如何回看测试助手的处理过程？", "job_process"),
        ("研发需求和研发任务有什么区别？", "sources"),
        ("如何上传 PRD 生成测试用例？", "sources"),
        ("管理员怎么回复意见？", "feedback"),
        ("如何按需求 ID 查看 AI 执行追踪？", "trace"),
        ("执行追踪保留多久？", "retention"),
        ("为什么没有追踪明细？", "retention"),
        ("生成的用例漏测了怎么排查？", "diagnose"),
        ("在哪里切换测试和产品角色？", "queue"),
        ("如何查看首页指派与审核？", "personal_inbox"),
        ("为什么小卡空闲还有待办？", "work_counts"),
        ("待办数和待澄清数为什么不一样？", "work_counts"),
        ("如何分配历史未分配的任务？", "transfer"),
        ("转派后原来的对话和进度会保留吗？", "transfer"),
        ("如何读取禅道链接？", "sources"),
        ("禅道需求没识别怎么办？", "sources"),
        ("怎么用禅道号编写用例？", "sources"),
        ("编写用例时忘了填禅道号怎么办？", "sources"),
        ("输入禅道号后为什么只回答问题？", "sources"),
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
        ("在线评审时怎么看步骤附件？", "case_steps"),
        ("分步执行怎么查看附件？", "case_steps"),
        ("步骤附件能预览 PDF 和 Excel 吗？", "case_steps"),
        ("评审单关闭后还能看附件吗？", "case_reviews"),
        ("测试计划中能修改步骤附件吗？", "test_plans"),
        ("局域网里复制附件链接失败怎么办？", "case_steps"),
        ("为什么打不开同事发的附件链接？", "case_steps"),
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
        ("如何从首页查询发版风险？", "desk_assistant"),
        ("今日工作概览的数字是什么意思？", "queue"),
        ("当前我是管理员admin登录，为什么首页待办里面没有指给我的评审单？", "case_reviews"),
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
        ('小卡分析太慢了，怎么中断任务？', 'interrupt_job'),
        ('怎么在首页上传设计文档？', 'home_files'),
        ('如何打开命令面板？', 'simple_workspace'),
        ('如何在首页创建自己的 Skill？', 'home_shortcuts'),
        ('怎么从首页导入离线用例？', 'case_import'),
        ('默认路径是什么？', 'case_import'),
        ('怎样继续上次的聊天？', 'home_shortcuts'),
        ('首页怎么关掉临时会话窗口？', 'home_shortcuts'),
        ('如何把 Word 里的测试用例导入用例库？', 'home_files'),
        ('PRD 缺少验收标准怎么办？', 'home_files'),
        ("怎么导入禅道用例？", "case_import"),
        ("如何按客户模板导出用例？", "client_excel"),
        ("精简后怎么找回被合并的测试点？", "refine"),
        ("冒烟测试、标准测试和完整测试有什么区别？", "risk"),
        ("本次暂缓和仅完整测试有什么区别？", "impact"),
        ("辅助设计会读取公司真实代码吗？", "assist"),
        ("获取公司代码辅助设计为什么点不了？", "assist"),
        ("自己测试时公司知识库辅助设计会读取哪些资料？", "assist"),
        ("小卡自检为什么保留原稿？", "review"),
        ("提示链接尚未读取怎么办？", "materials"),
        ("怎么向产品数字员工追问？", "product"),
        ("查规则时为什么找不到项目专用文档？", "rule_search"),
        ("业务规则如何登记上线？", "business_rules"),
        ("归并澄清怎么用？", "group_decisions"),
        ("如何打开研发决策驾驶舱？", "rd_cockpit"),
        ("在哪里查看 AI 效能评估？", "ai_efficiency"),
        ("怎么比较矩阵评测基线？", "ai_efficiency"),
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
        ("提示历史任务含未脱敏配置已隔离，还能删除吗？", "remove"),
        ("当前任务正在运行，能点击查看其他任务吗？", "tabs"),
        ("怎么手动创建用例？", "case_edit"),
        ("第一次用，怎么从需求生成测试用例？", "start"),
        ("输入框里怎么换行？按回车就发出去了", "navigation"),
        ("怎么把 bug 转成回归用例？", "bug"),
        ("历史业务规则和新需求冲突了怎么办？", "rules"),
        ("怎么把业务场景聚合成端到端流程？", "scenes"),
        ("聚合业务场景后怎么核对并发锁座和阶梯退票？", "scenes"),
        ("选座和退票的变更影响怎么分析？", "impact"),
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
        ("怎么设置 PRD 默认模板？", "prd_templates"),
        ("产品如何新建 PRD 文件？", "prd_files"),
        ("现行 PRD 怎么粘贴截图和插入表格？", "prd_editor"),
        ("如何把 Figma 链接插入 PRD？", "figma"),
        ("PRD 大图怎么解析？", "visual_docs"),
        ("怎么查看跨模块回归建议？", "flow_review"),
        ("知识中心怎么导入 Figma？", "figma"),
        ("无编号导入会覆盖定制预期吗？", "case_import"),
        ("导入换文件后为什么要重新预览？", "case_import"),
        ("不同环境的用例查重会建议复用吗？", "duplicates"),
        ("评审单关闭后如何修改结论？", "case_reviews"),
        ("重新导入用例后要复审吗？", "case_reviews"),
        ("移出测试计划后还能看执行历史吗？", "test_plans"),
        ("测试计划没填版本怎么按版本统计？", "test_plans"),
        ("如何给用例设置定制预期？", "case_expectations"),
        ("怎么创建测试计划并查看按版本模块执行人的多维统计报告？", "test_plans"),
        ("怎么从测试计划创建执行批次？", "execution_center"),
        ("怎么配对本地执行器？", "execution_center"),
        ("怎么按批次查看用例证据？", "execution_evidence"),
        ("怎么从失败证据生成禅道缺陷草稿？", "execution_evidence"),
        ("怎么在测试看板按版本和环境汇总批次？", "execution_dashboard"),
        ("为什么测试看板的实际验证覆盖率比批次低？", "execution_dashboard"),
        ("测试看板怎么核对未解决的失败？", "execution_dashboard"),
        ("为什么模拟通过后测试看板还显示失败？", "execution_dashboard"),
        ("测试看板按什么范围汇总？", "execution_dashboard"),
        ("如何生成并签核测试报告？", "execution_reports"),
        ("怎么把测试报告和截图归档到飞书？", "execution_reports"),
        ("如何将测试报告归档到飞书？", "execution_reports"),
        ("测试报告如何打包下载？", "execution_reports"),
        ("我能导出他人的测试报告吗？", "execution_reports"),
        ("测试资产怎么审核和复用？", "execution_assets"),
        ("如何复用测试资产里的业务规则？", "execution_assets"),
        ("测试资产如何沉淀转赠脚本？", "execution_assets"),
        ("怎么复用转赠脚本？", "execution_assets"),
        ("怎么在用例库发起在线评审并自动复核长期未使用的用例？", "case_reviews"),
    ]
    # New chapters must be discoverable from a user's question, not just their exact title.
    assert {key for _, key in queries} == set(guide.BY_ID)
    # Keep independent paraphrases above, then check every clickable question in all modes.
    queries = list(dict.fromkeys(queries + [
        (q["text"], a["id"]) for a in guide.ARTICLES for q in a["questions"]
    ]))
    for question, key in queries:
        assert guide.search(question, "start")[0]["id"] == key, question
    for mode in ("local", "hybrid", "cloud", "chatgpt"):
        for question, key in queries:
            res = client.post("/api/guide/ask", headers={"X-AI-Mode":mode},
                              data={"question":question, "article_id":"start"})
            assert res.status_code == 200 and res.headers["cache-control"] == "no-store", (mode, question, res.text[:120])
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
    assert {"tabs", "queue", "delegate"} <= set(guide.BY_ID["routing"]["related"])
    assert {"tabs", "delegate", "sources"} <= set(guide.BY_ID["queue"]["related"])
    assert "case_reviews" in guide.BY_ID["queue"]["related"]
    assert "queue" in guide.BY_ID["case_reviews"]["related"]
    for key, phrase in [
        ("tabs", "空白助手"), ("tabs", "保持页面打开"), ("queue", "今天需要你处理"),
        ("delegate", "等待指定"), ("sources", "后台读取禅道需求"),
        ("queue", "本人工作"), ("queue", "数字人管理"), ("queue", "提问已排队"),
        ("capacity", "账号并发"), ("files", "确认本次分析资料"),
        ("work_counts", "待审核用例"), ("output", "复用历史用例"), ("quality", "预期数值"),
        ("roles", "用户与角色"), ("ai_usage", "反馈与采纳率"), ("rule_search", "专用文档"),
        ("handoff", "用户需求"), ("yuque", "手动补充"), ("assist", "代码库对接中"), ("impact", "原标准范围"),
        ("product", "高级筛选"), ("feedback", "关联分析任务"), ("trace", "仅看异常和提醒"),
        ("retention", "保留设置"), ("diagnose", "漏测"),
        ("rd_product", "我的产品"), ("rd_project", "项目交付"), ("rd_overview", "当前迭代"),
        ("rd_project_tracking", "项目状态"), ("rd_execution", "执行总览"),
        ("rd_track_plan", "跟踪计划"),
        ("rd_dashboard", "跨项目研发大盘"), ("rd_risk", "发布风险评估"), ("rd_patrol", "数字员工巡检"),
        ("rd_matrix", "需求跟踪矩阵"), ("rd_testing", "测试总览"),
        ("rd_iteration", "暂不关联版本"), ("rd_request", "需求来源"),
    ]:
        assert phrase in guide.excerpt(guide.BY_ID[key])
        assert guide.search(phrase, "start")[0]["id"] == key
    assert "今日工作概览 → 测试数字员工" not in guide.manual()
    assert "在对话区按用途选择" not in guide.manual()
    modes = guide.excerpt(guide.BY_ID["modes"])
    assert "平台管理 → AI 配置与调度 → 模型配置" in modes and "管理员" in modes
    assert "在顶栏选择模型模式" not in guide.manual()
    assert "点击 ChatGPT 模式没有反应怎么办" in guide.manual()
    assert "云端视觉已配置" in guide.manual()
    assert "小卡对话和首页意图识别" in guide.manual()
    assert "其余 12 个场景" in guide.excerpt(guide.BY_ID["scene_models"])
    assert "13 个场景" not in guide.manual()
    assert "默认用 GPT-5.4" not in guide.manual()
    assert "恢复为 GPT-5.4" not in guide.manual()
    for phrase in ("模型对比评测", "应用推荐搭配", "GPT-6.3 Astra", "确认评测", "全部切回 ChatGPT"):
        assert phrase in guide.manual()
    for text in ("全部切回 ChatGPT", "platform.openai.com/api-keys", "GPT-5.4 mini"):
        assert text in guide.manual()


@pytest.mark.parametrize("question, key, label", [
    ("首页在哪里？", "navigation", "返回首页"),
    ("首页对话框的提示为什么随角色变化？", "routing", "业务岗位"),
    ("怎么切换风格？", "navigation", "个人设置"),
    ("如何返回工作台？", "navigation", "返回首页"),
    ("传统工作台哪些功能是演示？", "story_desk", "查看流程演示"),
    ("怎么回到 AI 对话？", "navigation", "继续对话"),
    ("怎么返回 AI 对话？", "navigation", "继续对话"),
    ("全部功能里能搜哪些功能？", "simple_workspace", "常用操作"),
    ("平台管理 → AI 观测与安全 → AI 调用与反馈 → Token 消耗", "ai_usage", "普通成员"),
    ("平台管理 → AI 配置与调度 → 数字员工列表", "admin", "管理员"),
    ("我的意见在哪里？", "feedback", "个人设置 → 我的意见"),
    ("个人设置 → 我的意见", "feedback", "查看进度和回复"),
    ("系统配置在哪里？", "limits", "系统参数配置"),
    ("平台管理 → 系统管理 → 用户与角色", "roles", "新建用户"),
    ("平台管理 → 系统管理 → 文件与导出授权", "roles", "下载原件"),
    ("平台管理 → AI 观测与安全 → AI 安全事件", "ai_security", "完整登录名"),
    ("平台管理 → AI 观测与安全 → AI 效能评估", "ai_efficiency", "决策与度量"),
    ("需求中心 → 决策与度量 → AI 效能评估", "ai_efficiency", "平台管理"),
    ("需求中心 → 决策与度量 → 研发决策驾驶舱", "rd_cockpit", "需求池权限"),
    ("如何从需求中心打开需求全景？", "story_desk", "需求与交付"),
    ("需求全景能用禅道编号查吗？", "story_desk", "当前库"),
    ("需求全景怎么查研发需求？", "story_desk", "进行中"),
    ("如何关联本地需求和禅道需求？", "story_links", "同类型"),
    ("谁能关联或解除禅道需求？", "story_links", "平台测试权限"),
    ("平台管理 → AI 观测与安全 → AI 执行追踪", "trace", "仅管理员"),
    ("平台管理 → 系统管理 → 操作日志", "undo", "自己的操作"),
    ("平台管理 → 系统管理 → PRD 模板管理", "prd_templates", "新建模板"),
    ("平台管理 → AI 配置与调度 → 模型配置 → 云端密钥", "credentials", "管理员"),
    ("成员与权限", "roles", "用户与角色"),
    ("AI 对话在哪里？", "tabs", "测试工作台"),
    ("如何关闭指引？", "guide", "原来的工作页面"),
    ('如何中断小卡的测试任务？', 'interrupt_job', '中断'),
    ('中断后怎么继续处理？', 'interrupt_job', '继续处理'),
    ('为什么点击中断后还在等待？', 'interrupt_job', '已发出'),
    ('自己测试时能中断读取需求吗？', 'interrupt_job', '重新读取'),
    ('怎么在首页上传设计文档？', 'home_files', '上传文件'),
    ('怎么从全部功能直达驾驶舱和效能评估？', 'simple_workspace', 'AI 效能评估'),
    ('怎么用 Tab 补齐上次的问题？', 'simple_workspace', '灰字'),
    ('怎样清空本地记忆又保留历史对话？', 'simple_workspace', '本地记忆'),
    ('如何在首页创建自己的 Skill？', 'home_shortcuts', '新建 Skill'),
    ('首页怎么用头脑风暴技能？', 'work_skills', '手动指定'),
    ('怎样编辑个人指令？', 'home_shortcuts', '我的技能'),
    ('我的技能在哪里？', 'home_shortcuts', '新建 Skill'),
    ('如何编辑我的技能？', 'home_shortcuts', '编辑'),
    ('文档技能怎么使用？', 'home_files', '选择需求文档'),
    ('头脑风暴怎么用？', 'work_skills', '多方案对比'),
    ('为什么不能勾选第四个技能？', 'work_skills', '最多 3 项'),
    ('如何打开首页技能？', 'work_skills', '工作方法'),
    ('如何切换首页工作方法模型？', 'scene_models', '首页工作方法'),
    ('怎样查看通用技能的步骤？', 'work_skills', '搜索技能'),
    ('怎么移除已选技能？', 'work_skills', '×'),
    ('怎么从首页导入离线用例？', 'case_import', '智能导入'),
    ('默认路径是什么？', 'case_import', '暂不分模块'),
    ('怎样继续上次的聊天？', 'home_shortcuts', '左侧「最近」'),
    ('首页怎么关掉临时会话窗口？', 'home_shortcuts', '只隐藏这张卡片'),
    ('怎么关闭首页的临时会话卡片？', 'home_shortcuts', '未发送的草稿'),
    ('关闭首页回复会删除历史对话吗？', 'home_shortcuts', '已保存的历史记录'),
    ('关闭首页卡片后还能继续追问吗？', 'home_shortcuts', '本轮上下文'),
    ('如何把 Word 里的测试用例导入用例库？', 'home_files', '预览并导入用例'),
    ('PRD 缺少验收标准怎么办？', 'home_files', '确认并继续'),
    ("订单管理怎么直接升级版本，不新建项目？", "rd_product", "所属产品 · 订单管理"),
    ("产品的回归清单为什么项目列是空的？", "rd_release", "项目列留空"),
    ("跨项目研发大盘怎么查逾期？", "rd_dashboard", "有逾期"),
    ("在哪看版本发布风险评估？", "rd_risk", "迭代 Bug"),
    ("怎么处理巡检待办？", "rd_patrol", "我的待办"),
    ("本地需求上下文在哪里看？", "story_desk", "交付进度"),
    ("如何对比评审版和现行 PRD？", "story_impact", "评审版本"),
    ("怎么做 PRD 智能评审？", "story_impact", "不调用模型"),
    ("PRD 送审前怎么检查规则冲突？", "prd_precheck", "修改建议"),
    ("在 PRD 编辑器里怎么做 AI 预检？", "prd_precheck", "开始预检"),
    ("预检能检查需求漏项和异常边界吗？", "prd_precheck", "规则冲突"),
    ("怎么跳过 AI 预检？", "prd_precheck", "确认提交产品评审"),
    ("PRD 预检会发到云端吗？", "prd_precheck", "脱敏"),
    ("谁能做 PRD 预检？", "prd_precheck", "项目产品"),
    ("AI 预检对照哪些现行业务规则？", "prd_precheck", "仍生效"),
    ("PRD AI 预检会检查哪些问题？", "prd_precheck", "异常边界"),
    ("提交产品评审前怎么检查异常边界？", "prd_precheck", "修改建议"),
    ("AI 预检会自动送审吗？", "prd_precheck", "不会自动"),
    ("只填链接怎么预检？", "prd_precheck", "通用规则"),
    ("AI 预检结果过期怎么办？", "prd_precheck", "重新预检"),
    ("如何逐条核对验收依据？", "story_checks", "缺少证据"),
    ("变更后怎么发起协同复核？", "story_checks", "500 字"),
    ("巡检决策后怎么关联协作？", "risk_followup", "预览协作"),
    ("生产 Bug 已验证就能解除风险吗？", "risk_followup", "线上验证"),
    ("传统风格在哪里看巡检待办？", "rd_patrol", "首页 → 我的待办"),
    ("为什么巡检问题没有进入我的待办？", "rd_patrol", "指定责任人"),
    ("小卡巡检会自动发版吗？", "rd_patrol", "不会代替"),
    ("首页怎么没有巡检待办？", "rd_patrol", "无对话权限"),
    ("工作台怎么没有巡检待办？", "rd_patrol", "首页"),
    ("没有对话权限能看到巡检待办吗？", "rd_patrol", "仍可在首页"),
    ("在哪里看巡检处理记录？", "rd_patrol", "最近 50 条"),
    ("巡检决策说明怎么填？", "rd_patrol", "500 字"),
    ("明天提醒是等到明天同一时间吗？", "rd_patrol", "北京时间"),
    ("巡检结果已变化怎么办？", "rd_patrol", "重新核对"),
    ("发布风险评估怎么查看证据？", "rd_risk", "事项详情"),
    ("为什么大盘没有巡检数据？", "rd_dashboard", "立即巡检"),
    ("发布风险评估就绪后能直接发版吗？", "rd_risk", "指定发版人"),
    ("跨项目研发大盘的数据怎么算？", "rd_dashboard", "统计一次"),
    ("跨项目研发大盘怎么打开测试总览？", "rd_dashboard", "待完成测试"),
    ("测试总览怎么导出 CSV？", "rd_testing", "导出 CSV"),
    ("测试总览中的计划未通过是什么意思？", "rd_testing", "已删除用例"),
    ("需求跟踪矩阵的待验收怎么算？", "rd_matrix", "测试完毕"),
    ("怎么更换已跟踪的计划？", "rd_track_plan", "调整跟踪"),
    ("怎么保存跟踪计划？", "rd_track_plan", "保存跟踪"),
    ("跟踪中和已关联有什么区别？", "rd_track_plan", "正式绑定"),
    ("需求跟踪矩阵怎么查未拆分的用户需求？", "rd_matrix", "未拆分"),
    ("没有平台测试权限为什么看不到测试总览里的计划详情？", "rd_testing", "隐藏计划详情"),
    ("测试总览怎么取消跟踪？", "rd_track_plan", "取消跟踪"),
    ("项目交付怎么设置计划开始和计划结束？", "rd_project_tracking", "不得早于"),
    ("项目交付里怎么只看我参与的项目？", "rd_project_tracking", "我参与的"),
    ("怎么在执行总览查看已延期的迭代？", "rd_execution", "最近动态"),
    ("三人协作怎么分配岗位？", "rd_product", "改由测试账号"),
    ("迭代 Bug 的影响版本怎么填？", "rd_bug", "另填测试包号"),
    ("Bug 提交冲突后怎么保留输入？", "rd_bug", "保留输入"),
    ("迭代 Bug 回归通过后怎么关闭？", "rd_verify", "自动关闭"),
    ("迭代 Bug 关闭后还要提交测试结果吗？", "rd_qa", "仍要提交测试结果"),
    ("怎么按迭代 Bug 编号反查版本？", "rd_progress", "回归人"),
    ("研发管理提交冲突后怎么保留输入？", "rd_focus", "先复制内容"),
    ("测试验收待办什么时候出现？", "rd_focus", "依次提醒测试"),
    ("研发管理里为什么看不到产品知识库？", "rd_product", "本人创建的独立 PRD"),
    ("新建产品怎么开启两人协作？", "rd_product", "所有初始模块"),
    ("两人协作可以选同一个账号吗？", "rd_iteration", "两个不同的账号"),
    ("两人协作怎么选开发岗位？", "rd_iteration", "后端、前端B、前端C"),
    ("研发管理怎么开启两人协作？", "rd_iteration", "首次建版"),
    ("产品和研发两个账号怎么从新建版本、提需求、拆分任务、开发、测试、验收到发版？", "rd_iteration", "发布版本"),
    ("两人协作怎么分工？", "rd_iteration", "产品负责人兼测试"),
    ("提需求到发版怎么走？", "rd_iteration", "完成迭代"),
    ("产品和研发怎么走完双人流程？", "rd_iteration", "提交产品评审"),
    ("两人协作怎么从提需求到发布版本？", "rd_iteration", "提交测试结果"),
    ("已有项目怎么设置双人分工？", "rd_project", "产品、测试、发版"),
    ("已有项目怎么开启两人协作？", "rd_project", "项目设置 → 编辑项目"),
    ("研发负责人怎么拆任务？", "rd_task", "拆分任务"),
    ("没有平台测试权限能提交测试结果吗？", "rd_qa", "无需平台测试权限"),
    ("没有 QA 权限怎么提交测试结果？", "rd_qa", "无需平台测试权限"),
    ("谁能发布版本？", "rd_release", "指定发版人"),
    ("更换项目发版人后未发布版本会移交吗？", "rd_release", "未发布版本"),
    ("更换发版人后版本归谁？", "rd_release", "已发布记录不变"),
    ("分析测试范围为什么还是灰色？", "materials", "跳过并分析"),
    ("补充资料是必填的吗？", "materials", "读取补充资料"),
    ("如何安装语雀助手？", "yuque", "授权并连接"),
    ("语雀附件如何下载？", "files", "上传附件"),
    ("公司代码辅助设计是模拟的吗？", "assist", "代码库对接中。"),
    ("为什么获取公司代码辅助设计是灰色的？", "assist", "不能勾选"),
    ("公司知识库辅助设计用的是真实资料吗？", "assist", "获取公司知识库辅助设计"),
    ("辅助设计的公司知识库还是内置样例吗？", "assist", "已授权 AI 使用"),
    ("公司知识库未匹配到相关资料，怎么办？", "assist", "原文权限"),
    ("如何查看需求池进度？", "pool", "查看详情"),
    ("本次需求忽略此范围怎么恢复？", "ignore", "确认本次不测试"),
    ("如何拆分测试点？", "edit", "保存并重新匹配"),
    ("分批分析的 Token 消耗怎么算？", "usage", "模型调用"),
    ("冒烟测试和标准测试有什么区别？", "risk", "评估测试策略"),
    ("本次暂缓是什么意思？", "impact", "原标准范围"),
    ("怎么撤销预选？", "risk", "按策略预选"),
    ("并发锁座和阶梯退票怎么聚合？", "scenes", "并发锁座"),
    ("退票手续费和并发锁座要选什么测试策略？", "risk", "手续费"),
    ("票务变更影响会暂缓哪些检查？", "impact", "座位图图例"),
    ("审核项和检查项有什么区别？", "counts", "待确认"),
    ("如何使用高级搜索查用例？", "case_search", "完整编号"),
    ("管理员怎么调整单文件上传大小限制？", "limits", "语雀"),
    ("如何按用例编号查找用例？", "case_search", "高级搜索"),
    ("在线评审时怎么看步骤附件？", "case_steps", "只读"),
    ("分步执行怎么查看附件？", "case_steps", "分步执行"),
    ("步骤附件能预览 PDF 和 Excel 吗？", "case_steps", "文字摘录"),
    ("评审单关闭后还能看附件吗？", "case_reviews", "仍可查看步骤附件"),
    ("测试计划中能修改步骤附件吗？", "test_plans", "仅供查看"),
    ("局域网里复制附件链接失败怎么办？", "case_steps", "手动复制"),
    ("为什么打不开同事发的附件链接？", "case_steps", "测试权限"),
    ("如何检查用例步骤完整性？", "case_steps", "关联已有"),
    ("如何用客户模板导出 Excel？", "client_excel", "预览导出"),
    ("产品知识问答怎么用？", "product", "高级筛选"),
    ("没有产品角色怎么在首页查产品知识？", "product", "标准产品"),
    ("产品知识问答一直转圈，怎么查看进度？", "product", "展开或收起"),
    ("产品问答怎么查看本地原文和语雀参考？", "product", "本地知识快照"),
    ("本地原文的表格显示不全，怎么查看整行？", "product", "同一单元格里的多行内容"),
    ("怎么定位引用的表格行并核对原始文本？", "product", "切换到「原文」"),
    ("产品问答在哪里打开禅道原链接？", "product", "新窗口"),
    ("为什么有些引用没有禅道原链接？", "product", "没有可用地址"),
    ("仅问答账号能打开引用里的禅道原链接吗？", "knowledge_access", "引用里没有"),
    ("产品问答里怎么放大查看图片和流程图？", "product", "按 Esc 返回文档"),
    ("查看本地原文时，表格里的图片在哪里？", "product", "表格单元格"),
    ("本地原文里的流程图没画出来，怎么查源码？", "product", "Mermaid 流程图"),
    ("引用里的图片不显示，会自动从外网加载吗？", "product", "外链图片不会自动加载"),
    ("看引用配图会把原图发给模型吗？", "product", "不会把原图发送给模型"),
    ("上传给产品问答的截图和引用配图有什么区别？", "product", "本轮背景"),
    ("能看产品问答里的配图就能下载原件吗？", "knowledge_access", "静态预览图"),
    ("产品问答里的配图还没迁到 OSS，能看吗？", "image_storage", "本地私有 OSS"),
    ("从首页写用例可以上传 PRD 吗？", "home_files", "确认资料并分析"),
    ("编写用例时忘了填禅道号怎么办？", "sources", "补充禅道需求号"),
    ("首页只输入「编写用例」，怎么补充禅道号？", "sources", "交给数字员工"),
    ("在小卡的新对话里编写用例，补完禅道号后怎么继续？", "sources", "确认执行"),
    ("关闭禅道号弹窗会丢失原来的要求吗？", "sources", "不会创建任务"),
    ("怎么从首页选用户需求写 PRD？", "desk_assistant", "创建并编辑"),
    ("首页查版本状态只看近一周吗？", "desk_assistant", "已关闭项目"),
    ("首页有哪些常用操作？", "navigation", "写用例"),
    ("怎么授权产品助手？", "doc_access", "同步记录"),
    ("手册直答是什么意思？", "guide", "模型解答"),
    ("需求池有什么用？", "pool", "用例库"),
    ("测试点分析会调用大模型吗？", "usage", "模型调用"),
    ("模糊搜索包括用例名称和执行步骤吗？", "case_search", "4000"),
    ("如何找回已忽略的测试点？", "match", "恢复"),
    ("历史文档归档池会被小卡自动召回吗？", "archive_purify", "进入AI知识库"),
    ("历史文档的配图缺失怎么办？", "archive_purify", "本机路径"),
    ("语雀归档的图片不显示怎么办？", "archive_purify", "提供原图"),
    ("语雀导出的 .bin 图片怎么处理？", "image_storage", "校验"),
    ("如何用AI合成现行PRD？", "feature_prd", "同步至 AI 知识库"),
    ("知识库里怎么直接新建 PRD 文档？", "prd_files", "创建并编辑"),
    ("新建 PRD 怎么选择所属产品和模块？", "prd_files", "切换产品会清空原模块"),
    ("在哪里管理 PRD 模板？", "prd_templates", "系统管理"),
    ("加载模板会覆盖 PRD 正文吗？", "prd_templates", "替换正文"),
    ("如何选择 202701抬头样式？", "prd_templates", "修订信息"),
    ("文档编辑功能在哪里？", "prd_files", "编辑为 PRD"),
    ("编辑为 PRD 会覆盖归档原文吗？", "prd_files", "归档原文不变"),
    ("在哪里打开 PRD 编辑器？", "prd_editor", "产品与模块目录"),
    ("如何在现行 PRD 里用斜杠命令？", "prd_editor", "行首"),
    ("PRD 编辑器怎么上传图片？", "prd_editor", "截图"),
    ("怎么在 PRD 里粘贴截图？", "prd_editor", "关键规则"),
    ("如何用 Markdown 编辑 PRD？", "prd_editor", "预览"),
    ("Mermaid 流程图无法预览怎么办？", "prd_editor", "flowchart"),
    ("现行 PRD 图片大小限制", "prd_editor", "32 MB"),
    ("如何解析 PRD 长图？", "visual_docs", "开始解析"),
    ("怎么批量解析历史文档图片？", "visual_docs", "200"),
    ("能跨页勾选批量解析吗，和送入 AI 对比的篇数一样吗？", "visual_docs", "1 至 5 篇"),
    ("如何修正图片连线或撤回确认？", "visual_docs", "撤回确认"),
    ("怎样把回归建议加入待确认？", "flow_review", "保存并重新匹配"),
    ("怎么让其他模块引用 PRD 中的 Figma 画框？", "figma", "重新同步"),
    ("怎么核对 Figma 影响范围？", "flow_review", "组件"),
    ("分支覆盖率在哪里看？", "flow_review", "待确认"),
    ("PRD 图片过期怎么办？", "prd_editor", "重新上传"),
    ("现行 PRD 版本冲突怎么办？", "prd_editor", "复制"),
    ("怎么在 PRD 里插入表格？", "prd_editor", "工具栏"),
    ("怎样用 Markdown 预览 Mermaid 流程图？", "prd_editor", "Mermaid"),
    ("怎么对比和恢复 PRD 历史版本？", "prd_editor", "保存现行口径"),
    ("保存现行口径会自动同步至 AI 知识库吗？", "prd_editor", "管理员"),
    ("现行 PRD 会自动回写语雀和飞书吗？", "prd_editor", "不会回写"),
    ("PRD 编辑器支持多人实时协作吗？", "prd_editor", "多人实时协作"),
    ("怎么在 PRD 里粘贴 Figma 节点链接？", "figma", "仅插入链接"),
    ("怎么选 Figma 画框？", "figma", "读取画框"),
    ("禅道需求里的 Figma 会自动读取吗？", "figma", "确认读取关联任务"),
    ("Figma 设计稿怎么归档？", "figma", "不会自动进入 AI 知识库"),
    ("Figma 返回 429 怎么办？", "figma", "限流"),
    ("Figma 没有权限怎么办？", "figma", "服务账号"),
    ("怎么在研发需求里关联多个 PRD 版本？", "rd_review", "10 篇"),
    ("PRD 评审通过后自动入库吗？", "prd_publish", "本轮"),
    ("PRD 评审后会自动同步到 AI 知识库吗？", "prd_publish", "产品评审"),
    ("PRD 通过评审后会自动归档旧版本吗？", "prd_publish", "旧版归档"),
    ("小卡还能检索旧版 PRD 吗？", "prd_publish", "当前"),
    ("PRD 评审版授权在哪里恢复？", "prd_publish", "确认恢复授权"),
    ("产品评审通过后会自动同步到 AI 知识库吗？", "prd_publish", "确认通过"),
    ("PRD 产品评审通过后同步的是哪个版本？", "prd_publish", "第 8 版"),
    ("小卡还会引用旧版本的 PRD 吗？", "prd_publish", "AI 知识库已归档"),
    ("为什么不能手动同步已评审的 PRD？", "prd_publish", "重新"),
    ("如何恢复评审版授权？", "prd_publish", "确认恢复授权"),
    ("小卡还会引用旧版 PRD 吗？", "prd_publish", "版本历史"),
    ("技术评审通过会同步 PRD 到知识库吗？", "prd_publish", "技术评审"),
    ("PRD 同步到 AI 知识库失败怎么重试？", "prd_publish", "重试"),
    ("怎么把技术设计和 PRD 评审版本关联起来？", "rd_review", "技术评审"),
    ("评审资料里的 Figma 会自动更新吗？", "rd_review", "快照"),
    ("PRD 评审版本怎么跟生效版对比？", "rd_review", "行号"),
    ("历次评审在哪里对比生效版？", "rd_review", "该轮锁定"),
    ("送审前如何对比生效版？", "rd_review", "不调用模型"),
    ("研发需求怎么委派小卡？", "rd_delegate", "打开小卡任务"),
    ("技术评审通过后怎么自动委派小卡？", "rd_delegate", "确认开启"),
    ("自动委派未入队怎么办？", "rd_delegate", "手动委派"),
    ("怎么查内部研发需求的执行追踪？", "trace", "SR-123"),
    ("怎么把研发需求委派给小卡？", "rd_delegate", "打开小卡任务"),
    ("怎么委派研发需求给小卡？", "rd_delegate", "打开小卡任务"),
    ("研发需求如何生成测试覆盖矩阵？", "rd_delegate", "范围审核"),
    ("研发需求的覆盖矩阵在哪？", "rd_delegate", "范围审核"),
    ("评审后怎么直接委派给小卡？", "rd_delegate", "原任务"),
    ("研发需求怎么关联 Figma？", "rd_review", "Figma 快照"),
    ("研发需求怎么绑定 PRD？", "rd_review", "添加版本"),
    ("研发需求怎么关联技术设计？", "rd_review", "技术评审"),
    ("技术评审通过后如何一键生成测试点覆盖矩阵？", "rd_delegate", "范围审核"),
    ("评审后委派小卡会读取公司知识库吗？", "rd_delegate", "历史用例库"),
    ("评审后委派小卡怎么处理待确认项？", "rd_delegate", "澄清结果及依据"),
    ("研发需求的 Figma 快照怎么参与分析？", "rd_delegate", "图注"),
    ("怎么刷新版本后重新选择 PRD？", "rd_review", "移除"),
    ("怎么打开小卡任务？", "rd_delegate", "打开小卡任务"),
    ("无编号导入会覆盖定制预期吗？", "case_import", "冲突时整行跳过"),
    ("导入换文件后为什么要重新预览？", "case_import", "原预览立即失效"),
    ("不同环境的用例查重会建议复用吗？", "duplicates", "适用环境未完全覆盖"),
    ("评审单关闭后如何修改结论？", "case_reviews", "重新开启"),
    ("重新导入用例后要复审吗？", "case_reviews", "产生新修订"),
    ("移出测试计划后还能看执行历史吗？", "test_plans", "已移出计划"),
    ("测试计划没填版本怎么按版本统计？", "test_plans", "未指定版本"),
    ("怎么预览生效预期？", "case_expectations", "查看结果"),
    ("小卡问了两次，如何同步到相同问题？", "decision", "选项"),
    ("如何批量澄清同一问题？", "group_decisions", "应用并重新匹配"),
    ("决策驾驶舱怎么筛选团队？", "rd_cockpit", "团队"),
    ("怎么核对 AI 效能评估的统计周期？", "ai_efficiency", "北京时间"),
    ("如何上传矩阵评测样本？", "ai_efficiency", "开始评测"),
    ("同一条用例被多个测试计划引用时执行结果相互独立吗？", "test_plans", "多维统计报告"),
    ("怎么计算实际验证覆盖率？", "execution_center", "证据完整"),
    ("本地执行器如何暂停接管？", "execution_center", "人工登录"),
    ("证据中心如何关联已有 Bug？", "execution_evidence", "刷新"),
    ("测试看板怎么统计未执行的用例？", "execution_dashboard", "范围外"),
    ("测试报告怎么导出证据包？", "execution_reports", "ZIP"),
    ("测试资产怎么沉淀业务规则？", "execution_assets", "保存草稿"),
    ("新任务怎么复用相似历史任务？", "context_suggestions", "项目知识"),
    ("首页如何复用上下文？", "context_suggestions", "每类最多 3 条"),
    ("首页怎么忽略推荐？", "context_suggestions", "查看推荐"),
    ("当前任务参考怎么插入输入框？", "context_suggestions", "确认复用"),
    ("怎么自动复核长期未使用的用例？", "case_reviews", "确认仍有效"),
])
def test_workflow_help(question, key, label):
    article = guide.direct_match(question)
    assert article and article["id"] == key
    assert guide.search(question, "start")[0]["id"] == key
    assert label in guide.excerpt(article)
    assert label in guide.manual().split(f'<a id="{key}"></a>')[1].split('<a id="')[0]


def test_no_confident_answer_for_unknown_or_task_specific_questions():
    assert guide.direct_match("需求 #4482 还漏了哪条必测要求？") is None
    assert guide.direct_match("我的项目里有多少本地文件？") is None
    assert guide.direct_match("帮我删除会员卡项目里的对话 #123") is None
    assert guide.direct_match("帮我从本地资料中查次卡转赠规则") is None
    assert guide.direct_match("帮我用头脑风暴技能设计次卡转赠方案") is None
    assert guide.direct_match("用多角色评审检查需求 #4482 是否能发版") is None
    assert guide.direct_match("帮我继续原任务 #4482 并提交测试结果") is None
    assert guide.direct_match("把上下文保留策略改成 360 天") is None
    assert guide.direct_match("帮我确认复用 #4482 的上次测试结果") is None
    for q in ("帮我把张三设成平台管理员", "替我新建用户并分配角色", "我的意见 #122 处理完了吗？",
              "为什么我的采纳率是38%？", "如何在数字人管理里设置周末值班？", "为什么我的需求 #1234 有 226 项待澄清？", "语雀助手能替我删除附件吗？",
              "现行 PRD 怎么导出成 PPT？", "替我把 PRD 恢复到版本 123",
              "帮我把 Figma 改成深色主题", "禅道 #1234 里的 Figma 为什么读取失败？",
              "帮我通过研发需求 #23 的技术评审", "替我把 SR #9 委派给小卡",
              "研发需求 #205 这轮评审用的是哪一版 PRD？",
              "帮我预检需求 #205 并提交产品评审", "这份退款 PRD 和现行规则冲突吗？",
              "帮我预检并提交产品评审",
              "帮我把研发需求 #23 和禅道需求 #23 关联", "解除本地需求 #17 的禅道关联",
              "需求 #36 的验收依据还有什么缺口？", "请替我回复 #8 的复核待办",
              "版本 V8.4 的巡检风险解除了吗？", "现在对我的 PRD 做 AI 评审并确认通过",
              "研发需求 #205 的 PRD 是否已经同步到 AI 知识库？",
              "需求 #123 的协作任务交给谁了？", "帮我催办版本 V3.2 的研发任务",
              "帮我归并澄清测试点 T03 和 T04", "上个月 AI 效能评估的采纳率是多少？",
              "这份矩阵比基线多漏测了哪些需求？", "研发决策驾驶舱里需求 #23 可以上线吗？",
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

    publication = guide.BY_ID["prd_publish"]
    question = "这次评审为什么不能同步到 AI 知识库？".ljust(2000, "。")
    response = client.post("/api/guide/ask", data={"article_id": "prd_publish", "question": question},
                           files=screenshot(), headers={"X-AI-Mode": "hybrid"})
    assert response.json()["route"] == "model"
    assert sent[-1]["question"] == question
    assert all(step in sent[-1]["manual"]["prd_publish"] for step in publication["steps"])

    for key in ("story_desk", "story_impact", "story_checks", "risk_followup", "prd_precheck", "rd_review", "prd_editor",
                "business_rules", "group_decisions", "rd_cockpit", "ai_efficiency", "required_coverage",
                "home_local", "work_sidebar", "product_workspace", "matrix_recovery",
                "navigation", "simple_workspace", "work_skills", "admin", "roles", "ai_usage", "feedback", "context_suggestions"):
        response = client.post("/api/guide/ask", data={"article_id": key, "question": question},
                               files=screenshot(), headers={"X-AI-Mode": "hybrid"})
        assert response.json()["route"] == "model" and sent[-1]["question"] == question
        assert all(step in sent[-1]["manual"][key] for step in guide.BY_ID[key]["steps"])


@pytest.mark.parametrize("question, key, label", [
    ("怎么给测试数字员工派活？", "delegate", "交给数字员工"),
    ("怎么从首页待办打开用例评审单？", "case_reviews", "去评审"),
    ("为什么首页待办看不到分配给我的评审单？", "case_reviews", "当前用例库"),
    ("如何从首页待办进入评审单？", "queue", "查看全部待办"),
    ("本人工作旁边的数字包括评审单吗？", "queue", "每张评审单算一项"),
    ("首页待办怎么按来源筛选？", "personal_inbox", "查看全部待办"),
    ("传统风格在哪里看指派与审核？", "personal_inbox", "首页 → 我的待办"),
    ("研发任务和协作待办为什么只有一条？", "personal_inbox", "合并"),
    ("为什么首页提醒我补派小卡？", "personal_inbox", "去补派"),
    ("需求变更复核如何从首页回复？", "personal_inbox", "协同复核"),
    ("测试计划哪些用例会进首页待办？", "personal_inbox", "待分派"),
    ("哪些执行记录需要我处理？", "personal_inbox", "缺陷草稿"),
    ("不是评审人也会收到首页待办吗？", "case_reviews", "意见"),
    ("哪些长期未用的用例会进首页待办？", "personal_inbox", "用例活性复核"),
    ("首页待办什么时候消失？", "personal_inbox", "刷新"),
    ("为什么禅道指派给我的需求没进首页待办？", "personal_inbox", "指派人"),
    ("管理员首页会看到所有处理中的意见吗？", "feedback", "接手"),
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
    ("确认读取关联任务卡死了", "task_read", "取消读取"),
    ("关联任务超时怎么继续读取？", "task_read", "原对话"),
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
    ("用例生成还有几步，待分析分段怎么看原文？", "batch", "查看原文"),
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
    assert guide.direct_match("小卡编写用例时参考了哪些知识库文档和 PRD，能覆盖 #456 吗？") is None
    assert guide.direct_match("确认读取关联任务 #456 失败了吗？") is None
    for question in ("#4482 还要排队多久？", "帮我把排队中的任务转派给小卡 03",
                     "为什么首页待办没有评审单 #2？", "帮我关闭评审单 #3",
                     "#1234 的端口应该填多少？", "帮我把需求 #4555 的草稿全部采纳", "为啥我的第 13 行显示密钥？",
                     "可以把正文图片自动同步给钉钉吗？", "小卡能帮我重置数据库权限吗？"):
        assert guide.direct_match(question) is None


def test_ac01_required_coverage_help(client):
    question = "资料已分析 2/2，为什么必测要求只覆盖 2/3？"
    article = guide.search(question, "batch")[0]
    assert article["id"] == "required_coverage"
    for source in ("batch", "matrix", "disabled", "rd_delegate", "delegate"):
        assert article["id"] in guide.BY_ID[source]["related"]
    faq = next(row for row in article["questions"] if row["text"] == question)
    answer = " ".join(faq["answer"])
    markdown = client.get("/api/guide/manual.md").text.split('<a id="required_coverage"></a>')[1].split('<a id=')[0]
    for label in ("已处理 2 / 2 段", "必测要求已覆盖 2 / 3 条", "查看原文", "补录此条",
                  "保存并重新匹配", "确认测试范围并生成用例"):
        assert label in answer and label in markdown
    for label in ("验收标准", "验收条件", "本地规则", "旧卡片", "人工审核", "定位测试点", "图片识别"):
        assert label in markdown


@pytest.mark.parametrize("key, question, labels", [
    ("files", "资料读取清单显示未读范围怎么办？", ["资料读取清单", "未读范围", "重新上传", "重新发起"]),
    ("files", "在原任务里怎么追问长文第 81 页的内容？", ["文件名", "第 81 页", "页码标记", "分段原文"]),
    ("batch", "怎么看分段原文的前后文？", ["查看原文", "位置", "前后文", "表头"]),
    ("usage", "上下文不足会自动转云端吗？", ["上下文", "工具", "输出", "云端"]),
    ("trace", "AI 执行追踪里超限未发送要收费吗？", ["管理员", "超限未发送", "余量", "不计入", "任务用量"]),
    ("usage", "任务用量包括哪些阶段？", ["任务用量", "提取测试点", "生成", "自检", "未知", "未定价", "首页"]),
    ("usage", "任务用量里的近日统计怎么看？", ["近日统计", "14 天", "本人", "任务类型", "P50", "P95", "重试", "未知"]),
    ("generation", "分批生成要反复读取整份资料吗？", ["6 个", "例外", "依据"]),
    ("draft", "逐条断言缺失如何处理？", ["逐条断言", "预期", "编辑后采纳", "剩余次数不变", "执行通过"]),
    ("rating", "结果评分提示页面过期怎么办？", ["刷新", "重新", "旧页面"]),
    ("tabs", "怎么放大测试助手的聊天区域？", ["顶部", "全域对话", "退出全域", "Esc"]),
    ("job_process", "小卡生成用例到哪一步了，还有哪些没做？",
     ["查看全部步骤", "读取需求", "确认资料", "分析与确认", "提取测试点", "审核范围", "生成用例", "下一步"]),
    ("job_process", "怎么收起整个步骤，再回看已完成的操作？",
     ["第 4 步 · 提取测试点", "收起", "定位", "处理明细"]),
    ("job_process", "在哪打开小卡参考的知识库文档？", ["只看来源", "查看资料", "版本", "关闭"]),
    ("task_read", "关联任务显示已完成，为什么还有失败项？", ["包含失败项", "11 项", "重试"]),
    ("task_read", "点了确认读取关联任务一直转圈，怎么查看进度？",
     ["第 2 步", "AI 处理过程", "任务编号", "已完成", "取消读取"]),
    ("task_read", "一个关联任务失败了，其他任务要重新读吗？",
     ["失败原因", "重试", "其他任务", "已成功"]),
    ("task_read", "取消读取或超时后，怎么继续读取关联任务？",
     ["60 秒", "180 秒", "原对话", "继续读取", "未完成"]),
    ("task_read", "禅道提示站点正在加载，会自动重试吗？",
     ["站点正在加载", "时限内", "最多再试 2 次", "格式错误", "登录失效", "拒绝", "不自动重试"]),
    ("task_read", "重试失败项和继续读取有什么区别？",
     ["至少 2 项", "重试失败项", "失败", "继续读取", "未完成", "已成功"]),
    ("task_read", "关联任务的正文图片未读全，为什么显示成功？",
     ["60 秒", "20 秒", "任务正文已保存", "计为成功", "任务描述与设计文档", "AI 处理过程", "补充 UI 截图"]),
    ("inline_images", "关联任务图片下载超时怎么办？", ["已保存", "核对原文", "补充 UI 截图"]),
    ("delegate", "委派任务显示正文图片未读全，怎么继续？",
     ["暂停", "我的待办", "原文", "补充 UI 截图", "确认分析"]),
    ("task_read", "关联任务读完了，为什么还有待处理附件？",
     ["任务描述与设计文档", "附件", "分析测试范围"]),
    ("delegate", "委派后有一项关联任务读取失败，怎么继续？",
     ["我的待办", "重试", "确认", "审核"]),
    ("interrupt_job", "关联任务读取中应该点中断还是取消读取？", ["取消读取", "委派", "中断"]),
    ("tabs", "读取关联任务时可以切换助手吗？", ["切换助手", "原对话"]),
    ("ai_activity", "AI 处理过程里能看到关联任务读取进度吗？", ["当前对话", "关联任务", "模型调用", "顶栏只供查看", "第 2 步"]),
    ("job_process", "小卡读到哪个关联任务了？", ["第 2 步", "AI 处理过程", "重试"]),
    ("job_process", "怎么定位文档里引用的段落？", ["定位引用", "回到开头", "部分内容"]),
    ("job_process", "点了文档却提示暂时无法查看怎么办？", ["权限", "版本", "重试"]),
    ("job_process", "为什么有些来源没有原文链接？", ["权限", "版本", "摘要", "临时"]),
    ("job_process", "小卡编写用例时参考了哪些知识库文档、旧用例和 PRD，在哪里看？",
     ["只看来源", "知识库", "历史用例", "PRD", "复用", "测试点"]),
    ("job_process", "匹配到旧用例就表示已经复用了吗？", ["候选", "复用", "覆盖矩阵"]),
    ("assist", "勾选公司知识库就一定会引用文档吗？", ["匹配", "只看来源", "授权"]),
    ("ai_activity", "怎么打开本人调用里的关联文档？", ["我的 AI 调用", "关联资料", "查看资料", "权限", "版本"]),
    ("pipeline", "第 6 步生成用例完成后还要审核吗？", ["待审核", "人工采纳", "正式库"]),
    ("ai_activity", "为什么 AI 处理过程里有资料数量却看不到标题？",
     ["我的 AI 调用", "关联资料", "权限", "版本", "标题"]),
    ("product", "产品问答里查到的资料都被回答引用了吗？", ["处理过程", "引用编号", "原文", "摘要", "已引用", "检索命中", "生成参考", "关联资料", "脱敏文本"]),
    ("guide", "怎么核对操作问答参考了哪些章节？", ["参考章节", "手册直答", "模型解答", "已读取", "已引用"]),
    ("work_skills", "怎么回看首页头脑风暴的处理步骤？", ["处理过程", "耗时", "不读取业务库"]),
    ("home_local", "如何核对个人项目中发给 AI 的本地片段？", ["确认发送给 AI", "处理过程", "不保存引文"]),
    ("product_workspace", "产品工作空间里怎么查看 AI 分析了哪些文件？", ["确认发送", "处理过程", "本次"]),
    ("prd_publish", "在 PRD 里问问小卡，怎么看参考了哪些知识？", ["草稿", "知识库", "处理过程", "权限", "关联资料", "未保存"]),
    ("home_files", "首页文档分析用了哪些行，怎么核对？", ["用模型深入分析", "关联资料", "行范围", "文件名"]),
    ("scene_models", "PRD 编辑器里问问小卡用哪个模型，会发到云端吗？",
     ["需求分析", "仅在本机", "PRD 问答", "我的 AI 调用"]),
    ("guide", "为什么操作问答的关联资料比参考章节多？", ["关联资料", "参考章节", "生成参考", "仅标题", "章节摘要", "完整步骤", "本次提供"]),
    ("job_process", "为什么小卡处理过程里的来源变少了？", ["48", "权限", "不可见"]),
    ("job_process", "小卡处理步骤很多，怎么只看来源？", ["只看来源", "全部步骤", "关联资料"]),
    ("archive_purify", "哪里能核对 AI 对比的历史文档？", ["AI 处理过程", "生成参考", "文档编号", "关联资料", "归档正文"]),
    ("feature_prd", "怎么核对 AI 合成现行 PRD 时参考的归档文档？", ["AI 处理过程", "生成参考", "归档", "合成前的现行稿", "关联资料", "原版本"]),
    ("prd_precheck", "PRD 预检引用了哪些规则？", ["AI 处理过程", "已引用", "规则", "关联资料", "复核版本"]),
])
def test_task_materials_handbook(client, key, question, labels):
    article = guide.search(question, "")[0]
    assert article["id"] == key
    faq = next(item for item in article["questions"] if item["text"] == question)
    markdown = client.get("/api/guide/manual.md").text.split(f'<a id="{key}"></a>')[1].split('<a id=')[0]
    for label in labels:
        assert label in "".join(faq["answer"]) and label in markdown
    for mode in ("local", "hybrid", "cloud", "chatgpt"):
        response = client.post("/api/guide/ask", headers={"X-AI-Mode": mode}, data={"question": question}).json()
        assert response["route"] == "manual" and response["sources"][0]["id"] == key
        assert all(label in response["answer"] for label in labels)


def test_task_read_help_links():
    for key in ("sources", "delegate", "interrupt_job", "materials", "tabs", "job_process", "ai_activity"):
        assert "task_read" in guide.BY_ID[key]["related"]
    assert {"sources", "materials", "interrupt_job", "yuque"} <= set(guide.BY_ID["task_read"]["related"])


def test_ac05_ac06_recovery_help(client):
    article = guide.search("规则回退后怎么继续？", "batch")[0]
    assert article["id"] == "matrix_recovery"
    for key in ("batch", "required_coverage", "rd_delegate", "delegate", "disabled", "review"):
        assert article["id"] in guide.BY_ID[key]["related"]
    markdown = client.get("/api/guide/manual.md").text.split('<a id="matrix_recovery"></a>')[1].split('<a id=')[0]
    assert all(step in markdown for step in article["steps"])
    for question, labels in [
        ("规则回退后怎么继续？", ("自己测试", "我的待办", "查看原文", "核对已有结果", "缩小批次重试")),
        ("缩小批次重试会覆盖其他段吗？", ("一段", "保留", "原授权", "模型用量")),
        ("为什么改了勾选还要重新核对？", ("勾选", "重新核对")),
        ("旧任务缺少核对记录怎么办？", ("旧任务", "查看原文", "核对已有结果", "缺少资料版本", "重新分析")),
        ("核对已有结果怎么填核对依据？", ("保存并重新匹配", "1–500 字", "确认核对", "本轮")),
        ("资料变了还能沿用上次的核对吗？", ("重新评审", "不会入库")),
    ]:
        faq = next(item for item in article["questions"] if item["text"] == question)
        assert all(label in "".join(faq["answer"]) for label in labels)
        for mode in ("local", "hybrid", "cloud", "chatgpt"):
            data = client.post("/api/guide/ask", headers={"X-AI-Mode": mode}, data={"question": question}).json()
            assert data["route"] == "manual" and data["sources"][0]["id"] == article["id"]
            assert all(label in data["answer"] for label in labels)
    assert guide.direct_match("需求 #4482 的回退测试点都核对完了吗？") is None


def test_business_rules_handbook(client, monkeypatch):
    """The same operational boundary must hold in UI, download and each model mode."""
    from app.ai_platform import gateway

    def no_model(*args, **kwargs):
        pytest.fail("业务规则手册直答不能发起模型请求")

    monkeypatch.setattr(gateway, "complete", no_model)
    chapter = guide.BY_ID["business_rules"]
    assert all("business_rules" in guide.BY_ID[key]["related"]
               for key in ("knowledge", "product", "rule_search", "prd_precheck", "grant", "verification", "rules"))
    markdown = client.get("/api/guide/manual.md").text.split('<a id="business_rules"></a>')[1].split('<a id=')[0]
    assert all(step in markdown for step in chapter["steps"])
    assert {"business_rules", "knowledge", "product"} <= guide.BY_ID.keys()
    cases = [
        ("如何新建业务规则？", "默认资料库"),
        ("业务规则怎么登记上线？", "上线凭据"),
        ("如何核对适用规则？", "客户项目优先"),
        ("业务规则的版本历史在哪看？", "版本历史"),
        ("客户规则和标准规则冲突怎么办？", "交叉冲突"),
        ("如何停用业务规则？", "停用原因"),
        ("小卡什么时候能引用已批准的业务规则？", "公司知识库"),
        ("小卡引用的业务规则已失效怎么办？", "重新匹配"),
    ]
    for question, expected in cases:
        assert guide.search(question, "knowledge")[0]["id"] == "business_rules"
        for mode in ("local", "hybrid", "cloud"):
            data = client.post("/api/guide/ask", headers={"X-AI-Mode": mode}, data={"question": question}).json()
            assert data["route"] == "manual" and data["sources"][0]["id"] == "business_rules"
            assert expected in data["answer"] and expected in markdown
    for question, expected in [("批准设计后产品问答就能引用吗？", "已上线规则"),
                               ("规则改版后，原来的上线版本还有效吗？", "仍沿用"),
                               ("测试人员能修改业务规则吗？", "查阅")]:
        faq = next(q for q in chapter["questions"] if q["text"] == question)
        assert expected in "".join(faq["answer"])
    assert guide.direct_match("客户 A 的退票规则 REFUND-01 到底上线了吗？") is None


@pytest.mark.parametrize("question, key, phrase", [
    ("历史用例的配置被遮挡，要怎么复核？", "audit_tips", "资料负责人"),
    ("为什么企业知识中心跳过了部分附件？", "knowledge", "脱敏副本"),
    ("旧版 Word 预览与原件不一致怎么处理？", "files", "登记全长"),
    ("两个环境的相同权限如何分别核对？", "batch", "表头"),
    ("配置资料已隔离，怎么恢复分析或导出？", "audit_tips", "重新读取"),
    ("确认卡的答复怎么列为必测条款？", "required_coverage", "将此答复列为必测条款"),
    ("逐条断言的等义改写如何核准？", "draft", "等义核准依据"),
    ("整卡转赠没有成功提示算通过吗？", "execution_center", "保持页面可见"),
    ("历史转赠实测为什么不能沉淀脚本？", "execution_assets", "同卡回读"),
])
def test_pilot_handoff_answers(question, key, phrase):
    article = guide.direct_match(question)
    assert article and article["id"] == key
    faq = next(q for q in article["questions"] if q["text"] == question)
    assert phrase in "".join(faq["answer"])
    assert guide.search(question, "start")[0] is article
    assert phrase in guide.manual().split(f'<a id="{key}"></a>')[1].split('<a id="')[0]
    assert all(link in guide.BY_ID for link in article["related"])
