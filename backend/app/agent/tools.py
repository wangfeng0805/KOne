"""Agent 可调用的工具：检索、查看详情、模块树、弹出交互式决策确认卡、提交批量用例草稿、最终收尾。"""
import json
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from ..models import CASE_TYPES, STAGES, TestCase, User, Profile
from ..services.ai_safety import record_event
from ..services import advice, cases as case_svc, zentao
from ..services.modules import module_paths, split_hierarchy


@dataclass
class TurnContext:
    db: Session
    user: str
    library_id: int
    module_id: int | None
    attachment_ids: list[int] = field(default_factory=list)
    confirmed_meta: dict = field(default_factory=dict)       # 用户在决策卡确认过的归属与元数据
    seen: dict[int, dict] = field(default_factory=dict)      # 本轮检索/查看过的已有用例
    drafts: list[dict] = field(default_factory=list)         # 本轮生成的用例草稿
    project: str = ""
    decision_card: dict | None = None                        # 本轮弹出的交互式决策卡片
    database: bool = True                                   # 本次任务是否允许使用历史用例
    stage: str = "question"


def _tool(name: str, desc: str, props: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props, "required": required}}}


_STEP = {"type": "object", "properties": {
    "step": {"type": "string", "description": "具体操作步骤"},
    "expected": {"type": "string", "description": "该步骤可验证的预期结果（具体文案、状态、数值变化）"}},
    "required": ["step", "expected"]}

TOOLS = [
    _tool("search_cases", "在用例库中混合检索（语义向量+关键字）已有测试用例。生成新用例前必须先检索相关模块的历史用例。",
          {"query": {"type": "string", "description": "检索语句，支持自然语言场景描述或关键字"},
           "module_path": {"type": "string", "description": "限定模块路径片段，如 '会员卡/次卡'，可省略"},
           "priority": {"type": "array", "items": {"type": "integer"}, "description": "优先级过滤 1-4"},
           "case_type": {"type": "string", "enum": CASE_TYPES},
           "top_k": {"type": "integer", "description": "返回条数，默认 10，最大 30"}},
          ["query"]),
    _tool("get_case", "按 ID 查看单条已有用例的完整内容（4级菜单、前置条件、全部步骤与预期、关联文档）。",
          {"case_id": {"type": "integer"}}, ["case_id"]),
    _tool("list_modules", "列出当前系统的模块树路径（产品/模块/一级菜单/二级菜单），用于确定新用例归属。", {}, []),
    _tool("ask_user_decision",
          "当用户上传了 PRD/设计文档/UI图准备批量生成用例，且【产品-模块-一级菜单-二级菜单、版本、研发需求ID、生成范围、或 PRD 中存在歧义的业务规则】尚未经用户确认时，调用此工具弹出交互式决策卡片让测试人员选择或填写。注意：若本轮收到的是用户已点击决策卡片提交的确认结果，则不要重复弹出同一张卡，直接调用 propose_cases 批量生成。",
          {
              "title": {"type": "string", "description": "卡片标题，如 '生成前确认：归属菜单与业务口径'"},
              "show_hierarchy": {"type": "boolean", "description": "是否展示 产品-模块-一级菜单-二级菜单 与版本/需求ID表单（批量生成前设为 true；仅简单消歧提问设为 false）"},
              "product": {"type": "string", "description": "建议的产品/系统名（优先取 list_modules 一级节点，如 '会员卡'、'门票票务系统'）"},
              "module_name": {"type": "string", "description": "建议的模块名（如 '次卡'、'优惠券管理'）"},
              "menu_l1": {"type": "string", "description": "建议的一级菜单（可从 PRD/UI图提取，如 '多人卡管理'）"},
              "menu_l2": {"type": "string", "description": "建议的二级菜单（可从 PRD/UI图提取，如 '更换绑定成员'，无则留空）"},
              "candidate_paths": {"type": "array", "items": {"type": "string"},
                                  "description": "2-4 个供用户一键点选的候选路径，如 ['/会员卡/次卡', '/小程序/会员']"},
              "version": {"type": "string", "description": "从文档识别出的版本号（如 'v2.4'），未识别留空供用户填"},
              "requirement_ids": {"type": "string", "description": "从文档识别出的研发需求ID（如 'CR-108'），未识别留空供用户填"},
              "prd_doc": {"type": "string", "description": "PRD 文档名称或链接，多份用中文分号分隔，排除禅道需求和任务的编号及地址"},
              "design_doc": {"type": "string", "description": "研发设计文档名称或链接，多份用中文分号分隔，排除禅道需求和任务的编号及地址"},
              "case_type": {"type": "string", "enum": CASE_TYPES},
              "stage": {"type": "string", "enum": STAGES},
              "scope_options": {"type": "array", "items": {"type": "string"},
                                "description": "从 PRD/UI图拆解出的本次待生成功能模块/测试点清单（供用户勾选确认范围）"},
              "questions": {"type": "array", "items": {"type": "object", "properties": {
                  "id": {"type": "string"},
                  "question": {"type": "string", "description": "需要测试人员拍板的业务歧义或测试策略问题"},
                  "options": {"type": "array", "items": {"type": "string"}, "description": "2-4 个清晰候选项，推荐项放第一个"},
                  "multi": {"type": "boolean", "description": "是否允许复选"}},
                  "required": ["id", "question", "options"]}},
          },
          ["title", "show_hierarchy"]),
    _tool("propose_cases",
          "批量提交生成的结构化测试用例草稿，供测试人员在界面审阅、勾选采纳或编辑。字段需完整覆盖产品-模块-一级菜单-二级菜单、前置条件、步骤与预期、优先级、类型、阶段、关键字等。",
          {"cases": {"type": "array", "items": {"type": "object", "properties": {
              "point_ids": {"type": "array", "items": {"type": "string"}},
              "title": {"type": "string", "description": "格式：功能点-具体场景，如 '次卡续卡-在续卡期内发起续卡支付成功'"},
              "product": {"type": "string", "description": "产品"},
              "module_name": {"type": "string", "description": "模块"},
              "menu_l1": {"type": "string", "description": "一级菜单"},
              "menu_l2": {"type": "string", "description": "二级菜单"},
              "precondition": {"type": "string", "description": "前置条件：账号角色、数据状态、开关配置"},
              "steps": {"type": "array", "items": _STEP},
              "priority": {"type": "integer", "description": "1 核心主流程 / 2 重要分支与关键校验 / 3 一般场景 / 4 边缘与UI细节"},
              "case_type": {"type": "string", "enum": CASE_TYPES},
              "stage": {"type": "string", "enum": STAGES},
              "keywords": {"type": "string", "description": "逗号分隔的关键字"},
              "version": {"type": "string"},
              "requirement_ids": {"type": "string"},
              "prd_doc": {"type": "string"},
              "design_doc": {"type": "string"}},
              "required": ["title", "steps", "priority"]}},
           "basis": {"type": "string", "description": "生成依据：基于哪份 PRD/UI图、参考了哪些历史用例 ID"}},
          ["cases"]),
    _tool("final_answer", "提交本轮最终回答，每轮必须以它结束。已弹出决策卡或草稿卡时，answer 只写 1-3 句简明引导语，不要把卡片内容在正文里重复抄一遍。",
          {"answer": {"type": "string", "description": "给测试人员看的简明中文回复"},
           "card_intent": {"type": "string", "enum": ["none", "case_list", "case_drafts", "decision_card"],
                           "description": "decision_card=展示交互式确认卡；case_drafts=展示生成的用例草稿；case_list=展示已有用例；none=纯文字"},
           "item_ids": {"type": "array", "items": {"type": "integer"},
                        "description": "case_list 时要展示的已有用例 ID"}},
          ["answer", "card_intent"]),
]


def _resolve_module(ctx: TurnContext, fragment: str | None) -> int | None:
    if not fragment:
        return ctx.module_id
    frag = "/" + fragment.strip().strip("/")
    paths = module_paths(ctx.db, ctx.library_id)
    exact = [mid for mid, p in paths.items() if p == frag]
    if exact:
        return exact[0]
    partial = sorted((p, mid) for mid, p in paths.items() if frag in p)
    return partial[0][1] if partial else None


def search_cases(ctx: TurnContext, query: str, module_path: str | None = None,
                 priority: list[int] | None = None, case_type: str | None = None, top_k: int = 10):
    if not ctx.database:
        return {"error": "本次委派未授权使用历史用例库"}
    filters = {"library_id": ctx.library_id, "module_id": _resolve_module(ctx, module_path),
               "priority": priority, "case_type": case_type, "status": ["active", "draft", "investigate"]}
    filters["project"] = ctx.project
    hits = case_svc.search(ctx.db, query, filters, min(int(top_k or 10), 30))
    hits = [h for h in hits if advice.allowed(h.get("projects") or [],ctx.project)]
    for h in hits:
        ctx.seen[h["id"]] = h
    return {"count": len(hits), "cases": [
        {"id": h["id"], "title": h["title"], "module": h["module_path"], "priority": h["priority"],
         "keywords": h.get("keywords", ""), "steps": h["steps_preview"]} for h in hits]}


def get_case(ctx: TurnContext, case_id: int):
    if not ctx.database:
        return {"error": "本次委派未授权使用历史用例库"}
    case = ctx.db.get(TestCase, int(case_id))
    if not case or case.status == "deleted" or case.library_id != ctx.library_id or not advice.allowed(case.projects or [], ctx.project):
        return {"error": f"用例 {case_id} 不存在"}
    path = module_paths(ctx.db).get(case.module_id, "")
    ctx.seen[case.id] = case_svc.brief(case, path)
    return case_svc.to_dict(case, path)


def list_modules(ctx: TurnContext):
    paths = sorted(module_paths(ctx.db, ctx.library_id).values())
    return {"count": len(paths), "modules": paths[:300]}


def ask_user_decision(ctx: TurnContext, title: str, show_hierarchy: bool = True,
                      product: str = "", module_name: str = "", menu_l1: str = "", menu_l2: str = "",
                      candidate_paths: list[str] | None = None, version: str = "",
                      requirement_ids: str = "", prd_doc: str = "", design_doc: str = "",
                      case_type: str = "功能测试", stage: str = "功能测试阶段",
                      scope_options: list[str] | None = None, questions: list[dict] | None = None):
    # 若当前左侧已选中某模块，且模型未推断出产品，用当前选中模块兜底预填
    if show_hierarchy and not product and ctx.module_id:
        cur_path = module_paths(ctx.db, ctx.library_id).get(ctx.module_id, "")
        product, module_name, menu_l1, menu_l2 = split_hierarchy(cur_path)
    qs = []
    for idx, q in enumerate(questions or [], 1):
        opts = [str(o).strip() for o in (q.get("options") or []) if str(o).strip()]
        if q.get("question") and opts:
            qs.append({
                "id": str(q.get("id") or f"q{idx}"),
                "question": str(q["question"]).strip(),
                "options": opts[:6],
                "multi": bool(q.get("multi", False)),
            })
    scopes = [str(s).strip() for s in (scope_options or []) if str(s).strip()]
    cands = [str(p).strip() for p in (candidate_paths or []) if str(p).strip()]
    ctx.decision_card = {
        "type": "decision_card",
        "title": title or "请确认生成参数",
        "show_hierarchy": bool(show_hierarchy),
        "hierarchy": {
            "product": product.strip(),
            "module_name": module_name.strip(),
            "menu_l1": menu_l1.strip(),
            "menu_l2": menu_l2.strip(),
        },
        "candidate_paths": cands[:6],
        "meta": {
            "version": version.strip(),
            "requirement_ids": requirement_ids.strip(),
            "prd_doc": prd_doc,
            "design_doc": design_doc,
            "case_type": case_type if case_type in CASE_TYPES else "功能测试",
            "stage": stage if stage in STAGES else "功能测试阶段",
        },
        "scope_options": scopes[:20],
        "questions": qs[:6],
        "attachment_ids": list(ctx.attachment_ids),
    }
    zentao.clean_document_fields(ctx.decision_card["meta"])
    return {"status": "decision_card_prepared",
            "note": "交互式确认卡已准备好，请立即调用 final_answer(card_intent='decision_card') 结束本轮，等待用户在卡片上确认。"}


def propose_cases(ctx: TurnContext, cases: list[dict], basis: str = ""):
    cm = ctx.confirmed_meta or {}
    ch = cm.get("hierarchy") or {}
    cmeta = cm.get("meta") or {}
    report = []
    for c in cases[:60]:
        steps = [{"step": str(s.get("step", "")), "expected": str(s.get("expected", "")), "level": 0}
                 for s in c.get("steps", []) if isinstance(s, dict) and (s.get("step") or s.get("expected"))]
        p0 = str(ch.get("product") or c.get("product") or "").strip()
        p1 = str(ch.get("module_name") or c.get("module_name") or "").strip()
        p2 = str(ch.get("menu_l1") or c.get("menu_l1") or "").strip()
        p3 = str(ch.get("menu_l2") or c.get("menu_l2") or "").strip()
        if not p0 and c.get("module_path"):
            p0, p1, p2, p3 = split_hierarchy(str(c.get("module_path")))
        if not p0 and ctx.module_id:
            p0, p1, p2, p3 = split_hierarchy(module_paths(ctx.db, ctx.library_id).get(ctx.module_id, ""))
        mpath = "/" + "/".join(x for x in (p0, p1, p2, p3) if x) if any((p0, p1, p2, p3)) else ""

        ctype = c.get("case_type") or cmeta.get("case_type") or "功能测试"
        stage = c.get("stage") or cmeta.get("stage") or "功能测试阶段"
        draft = {
            "draft_id": f"d{len(ctx.drafts) + 1}",
            "point_ids": c.get("point_ids") or [],
            "title": str(c.get("title", "")).strip()[:512],
            "product": p0,
            "module_name": p1,
            "menu_l1": p2,
            "menu_l2": p3,
            "module_path": mpath,
            "precondition": str(c.get("precondition", "")).strip(),
            "steps": steps,
            "priority": min(max(int(c.get("priority") or 2), 1), 4),
            "case_type": ctype if ctype in CASE_TYPES else "功能测试",
            "stage": stage if stage in STAGES else "功能测试阶段",
            "keywords": str(c.get("keywords", "")).strip(),
            "version": str(cmeta.get("version") or c.get("version") or "").strip(),
            "requirement_ids": str(cmeta.get("requirement_ids") or c.get("requirement_ids") or "").strip(),
            "prd_doc": cmeta.get("prd_doc", c.get("prd_doc")),
            "design_doc": cmeta.get("design_doc", c.get("design_doc")),
            "attachment_ids": list(ctx.attachment_ids),
            "basis": basis,
        }
        zentao.clean_document_fields(draft)
        if not draft["title"]:
            continue
        draft["projects"] = [ctx.project] if ctx.project else []
        sims = advice.compare(ctx.db, ctx.library_id, draft, project=ctx.project, limit=3) if ctx.database else []
        draft.update(similar=sims, quality=advice.quality(draft))
        ctx.drafts.append(draft)
        report.append({"draft_id": draft["draft_id"], "title": draft["title"],
                       "possible_duplicates": [s["id"] for s in draft["similar"]]})
    return {"accepted_as_drafts": len(report), "drafts": report,
            "note": "草稿已提交到界面供测试人员采纳。"}


IMPLS = {
    "search_cases": search_cases,
    "get_case": get_case,
    "list_modules": list_modules,
    "ask_user_decision": ask_user_decision,
    "propose_cases": propose_cases,
}


_READ = frozenset(("list_modules", "get_case", "search_cases"))
_STAGES = {
    "question": _READ,
    "analyze": _READ | {"ask_user_decision"},
    "confirm_generation": frozenset(("get_case", "propose_cases")),
}


def allowed_tools(ctx):
    names = _STAGES.get(ctx.stage, frozenset())
    return names if ctx.database else names - {"get_case", "search_cases"}


def current_qa(ctx):
    # Query columns, not an ORM object cached when the long-running turn started.
    row = (ctx.db.query(User.role, Profile.jobs).outerjoin(Profile, Profile.user_id == User.id)
           .filter(User.username == ctx.user).first())
    return bool(row and (row.role == "admin" or "QA" in (row.jobs or [])))


def dispatch(ctx: TurnContext, name: str, raw_args: str) -> dict:
    if name not in allowed_tools(ctx) or not current_qa(ctx):
        record_event(ctx.user, "tool", "denied", "permission")
        return {"error": "当前账号或任务阶段未授权该工具"}
    try:
        args = json.loads(raw_args or "{}")
    except (TypeError, ValueError, RecursionError):
        return {"error": "参数不是合法 JSON"}
    if not isinstance(args, dict):
        return {"error": "请使用工具约定的参数"}
    fn = IMPLS.get(name)
    if not fn:
        return {"error": f"未知工具 {name}"}
    try:
        return fn(ctx, **args)
    except (TypeError, ValueError):
        return {"error": "请核对工具参数"}
    except Exception:  # Never return database or filesystem exceptions to the model.
        return {"error": "工具执行失败，请核对任务和权限"}
