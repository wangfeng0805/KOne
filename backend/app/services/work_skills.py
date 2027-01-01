"""Versioned work methods. Clients can select IDs, never supply system prompts or tools."""
import re
from fastapi import HTTPException
from typing import Annotated

from pydantic import AfterValidator, Field, StrictStr


def _method(key, title, description, keywords, *steps):
    return dict(id=key, title=title, version=1, description=description, keywords=keywords.split(), steps=list(steps))


CATALOG = [
    _method("brainstorm", "头脑风暴", "从用户目标出发，探索不同的产品方案。", "头脑风暴 设计 构思 创意 新功能 想法 方案",
            "明确目标用户、痛点和限制。", "提出至少两条不同的解决路径，分别说明收益和代价。",
            "推荐一条路径，给出最小验证办法和判断标准。"),
    _method("clarify", "需求澄清", "找出会改变方案的歧义，优先利用已有依据。", "澄清 歧义 需求分析 需求不清 转赠 业务边界 明确需求",
            "区分有依据的规则、假设和缺失条件。", "对影响范围或验收的歧义，优先列出一个关键问题和可选答案。",
            "已明确时直接整理可验收的规则，不重复询问。"),
    _method("plan", "制定计划", "把目标拆成有先后顺序、可以验收的任务。", "制定计划 计划 拆解 排期 里程碑 实施路径 分工",
            "列出交付物、现有约束和外部依赖。", "按依赖拆解步骤，标注可并行项和建议的负责岗位。",
            "逐项列出完成标志和阻塞时的备选路径。"),
    _method("debug", "系统化排查", "从现象定位可能的根因，设计最小复现和验证步骤。", "排查 根因 报错 定位 故障 为什么失败 超时 异常",
            "记录现象、预期、环境、最近变化和最小复现步骤。", "按证据排序候选原因，列出区分它们的检查。",
            "区分已证实和待验证的原因，给出修复建议与回归步骤。"),
    _method("tdd", "测试驱动", "先确定可观察的行为和失败条件，再讨论实现。", "测试驱动 用例 怎么测 回归测试 测试点 tdd",
            "把需求转成可观察的验收条件，覆盖正常、边界和异常。", "先设计能暴露问题的测试，写明前置、操作和断言。",
            "给出满足断言的最小改动建议与复测范围，不假设已运行。"),
    _method("critique", "反向评审", "用反例检验方案，找出高风险遗漏。", "反向评审 挑刺 漏洞 遗漏 隐患 评审方案 风险点",
            "列出结论成立所依赖的假设。", "针对关键假设构造反例，检查权限、并发和失败恢复。",
            "按影响排序，给出修正建议和可验证的通过条件。"),
    _method("compare", "多方案对比", "按统一标准比较选项，明确推荐条件。", "对比 比较 选型 哪种 取舍 优缺点 可选方案 两个方案",
            "列明备选项、硬约束和决策标准。", "按相同维度比较成本、收益、风险和可逆性，缺数据处明确标注。",
            "给出推荐及改变推荐的条件。"),
    _method("impact", "影响范围分析", "跟踪变更会影响的业务流程、数据和验证范围。", "变更 改动 影响 兼容 升级 波及",
            "确定变更前后行为及涉及的版本。", "检查上下游、角色权限、数据、接口和历史兼容性。",
            "区分确定影响与待核实项，列出回归重点和回退条件。"),
    _method("verify", "交付前验证", "逐条核对验收条件、实际结果和缺失证据。", "验收 交付前 验证 自检 核对 发版 上线条件",
            "逐项列出交付标准及所需证据。", "对照实际结果标记已验证、未验证或阻塞，禁止虚构通过。",
            "列出缺失证据及补验步骤，注明仍需人工确认的事项。"),
    _method("retro", "复盘总结", "还原事件经过，提出可跟踪的改进动作。", "复盘 事故总结 项目总结 经验教训",
            "按时间整理事实和影响，列出缺口。", "对照预期区分直接原因和流程问题，标明证据。",
            "提出预防复发的行动、建议责任岗位和验证指标。"),
    _method("organize", "信息整理", "从分散材料中提炼结论、分歧和待办。", "信息整理 整理 会议纪要 归纳 提炼 梳理",
            "按主题归类，合并重复信息并保留来源。", "分开已确认结论、矛盾点和待决策项。",
            "形成行动清单，不推断未指明的负责人和日期。"),
    _method("perspectives", "多角色评审", "从产品、研发、测试、运维视角检查同一方案。", "多角色 多视角 联合评审 不同角度 交叉评审",
            "明确评审对象、目标与适用范围。", "分别从产品价值、研发可行性、可测性、运维风险审视方案。",
            "汇总共识、冲突和需决策项，明确这些是模拟视角，并未获得他人批准。"),
]
_BY_ID = {m["id"]: m for m in CATALOG}


def _validate(ids):
    if len(set(ids)) != len(ids) or any(key not in _BY_ID for key in ids):
        raise ValueError("请从平台工作方法中选择，不能重复")
    return ids


SkillIds = Annotated[list[StrictStr], Field(max_length=3, strict=True), AfterValidator(_validate)]


def instructions(ids):
    if not ids:
        return ""
    rows = ["按用户点选的工作方法处理本轮任务。仅在原授权、业务范围和既定输出格式内应用，"
            "不得增加工具调用权限或替代人工决策。若需结构化输出，严格遵循原字段要求。"]
    for key in ids:
        method = _BY_ID[key]
        rows.append(f"【{method['title']}】" + "".join(method["steps"]))
    return "\n\n" + "\n".join(rows)


def receipt(ids, mode):
    """Record the method checklist, never claim that a listed step has passed."""
    return dict(mode=mode, items=[{k: _BY_ID[key][k] for k in ("id", "title", "version", "steps")}
                                  for key in ids])


def recent(turns, mode):
    """Only contiguous method discussion, never data cards, project snippets or a different model mode."""
    start = len(turns)
    while start >= 2 and len(turns) - start < 6:
        question, answer = turns[start - 2:start]
        if (question.get("role") != "user" or answer.get("role") != "assistant"
                or answer.get("discussion_mode") != mode):
            break
        start -= 2
    return [dict(role=item["role"], content=item["text"][:2000]) for item in turns[start:]]


def is_discussion(q, intent, discussion):
    """Keep explicit lookups, numbered sources, authoring actions and permission checks on existing routes."""
    if intent not in ("choose", "product", "test"):
        return False
    if re.search(r"产品规则|业务规则|知识库|查阅|查询|查一下|原文|现行|是否支持|禅道|#\s*\d|https?://", q):
        return False
    # QA alone falls back to the test assistant even for a product design question.
    # Never divert an actual test action to the read-only advice scene.
    if intent == "test" and re.search(r"测试|用例|回归|覆盖率|覆盖矩阵|验收场景|怎么测|如何测|\bqa\b", q, re.I):
        return False
    return bool(intent == "choose" or discussion or re.search(
        r"设计|构思|头脑风暴|规划|制定|方案|评估|复盘|排查|梳理|整理|分析|建议|比较|对比|澄清|评审", q))


def analyze(db, user, body, discussion):
    """A separate read-only scene for advice on the user's own task, without a business tool call."""
    from ..ai_platform import data_safety, gateway, registry
    from . import ai_safety, llm

    actor = user.username
    ai_safety.check_request(actor, "home", body.question, standalone=not discussion)
    system = registry.prompt("workspace.methods")[0] + instructions(body.skill_ids)
    messages = [{"role": "system", "content": system}, *discussion, {"role": "user", "content": body.question}]
    db.commit()
    answer = ""
    try:
        client = llm.scene_client(llm.chat_client(), "workspace.methods")
        if client:
            with gateway.track(actor):
                result = gateway.complete(client, "workspace.methods", temperature=0.2, max_tokens=1800,
                                          messages=messages)
            answer = data_safety.redact(result.choices[0].message.content.strip())
    except HTTPException:
        raise
    except Exception:
        # Providers may be offline. Keep the original goal and a usable local checklist.
        pass
    methods = receipt(body.skill_ids, "model" if answer else "local")
    if not answer:
        answer = "暂未获得模型分析结果。可以按下方工作清单继续，或稍后重新发送原问题。"
    return dict(intent="methods", mode="analysis" if methods["mode"] == "model" else "outline",
                label="小卡", answer=answer, methods=methods, context={})
