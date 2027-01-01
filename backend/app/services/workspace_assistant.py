"""Home task registry and read-only role adapters. The browser never supplies an actor or a URL."""
import json
import re
import unicodedata

from fastapi import HTTPException

from ..ai_platform import gateway, registry
from . import case_reviews, feature_specs, llm, story_desk, work_skills
from .zentao import story_command_id

# key: (quick prompt, role label, continuation prompts)
TOOLS = {
    "progress": ("查研发进度", "项目交付", ("我的需求什么时候上线？", "哪些任务没完成？")),
    "release": ("近一周发版风险", "版本交付", ("未来一周发版风险", "过去一周发版情况")),
    "readiness": ("评估上线条件", "版本交付", ("有哪些阻塞项？", "任务完成情况")),
    "bugs": ("我的 Bug", "质量缺陷", ("待我处理", "我提出的", "待我验证", "重新激活")),
    "today": ("今日待办", "个人工作", ("我的 Bug", "我的需求进度")),
    "prd": ("写 PRD", "产品", ("查看现行 PRD", "如何写验收标准？")),
    "review": ("组织用例评审", "测试评审", ("待我评审", "我发起的评审", "怎么组织评审？")),
    "panorama": ("需求全景", "需求交付", ("变更影响分析", "查看验收依据", "我的复核待办")),
    "collaboration": ("任务协作", "任务协作", ()),
    "test": ("分析需求并生成用例", "测试", ()),
    "product": ("查产品规则", "产品知识", ()),
}
DELIVERY = ("progress", "release", "readiness", "bugs", "today")
BARE = re.compile(r"(?:需求\s*)?#?\s*[1-9]\d*\s*[?。]?")
VERSION = r"版本|迭代|发版|发布|v\s*\d|上线"
FOLLOW = r"当前|上周|下周|本周|一周|重开|未完成|没完成|继续|还有|那|它|其中|这个|这条|该|哪些|多少|谁|进度|风险|阻塞|完成|卡在|重新|只看|待我|我提出|我发起|详情|验证|时间|延期|逾期|未关闭|更新|原因|验收标准|怎么写"


def available(user, jobs, agents):
    allowed = [*DELIVERY, "collaboration", "panorama"]
    qa = not agents.get("kasiqa", {}).get("planned", True)
    if qa or "PM" in jobs or user.role == "admin":
        allowed.append("prd")
    if qa:
        allowed += ["review", "test"]
    if not agents.get("product", {}).get("planned", True):
        allowed.append("product")
    return allowed


def choices(keys):
    return [{"intent": k, "label": TOOLS[k][0]} for k in keys]


def classify(q, previous, allowed, source):
    """Actions outrank isolated nouns such as Bug, a requirement number or a role."""
    def has(pattern):
        return re.search(pattern, q, re.I)
    if story_desk.section(q) and not has(r"生成.*用例|用例评审"):
        return "panorama"
    if has(r"协作|催办|催一下|催一催|催进度|提醒(?:一下)?(?:负责人|执行人)|自动交接|登记工时|提交任务结果"):
        if has(r"版本|v\d+"):
            return "readiness"
        if has(r"需求|#\s*\d+"):
            return "progress"
        return "collaboration"
    if BARE.fullmatch(q):
        return "number"
    if has(r"用例.{0,24}(?:评审|拉.{0,4}审)|评审.{0,20}用例|待我评审|评审单|我发起的评审|组织.{0,5}评审"):
        return "review"
    if has(r"(?:生成|编写|补充|设计|写|创建|输出).{0,16}(?:用例|测试点)|回归用例|怎么测|如何测"):
        return "test"
    if has(r"prd|产品需求文档|撰写需求文档") and not has("测试点|测试用例"):
        return "prd"
    if previous in ("readiness", "release") and has(r"本周|上周|下周|过去一周|未来一周|上星期|下星期"):
        return "release"
    if previous == "progress" and has(r"^上线了吗|^什么时候上线|^何时上线"):
        return "progress"
    if has(r"需求|story|#\d+") and has(r"进展|进度|上线|排期|状态|跟踪|跟进|谁在|负责|延期|卡在|什么时候|交付时间|任务完成"):
        return "progress"
    if has(r"能否|能不能|能上|能发|具备|能上线|可以|可否|是否|评估|达标|条件|准入|准备好") and has(VERSION) and not has("一周|七天|7天|下周|本周"):
        return "readiness"
    if previous and has(r"^任务完成情况|^哪些任务没完成|^有哪些阻塞项"):
        return previous
    if has(r"这个版本|该版本|v[0-9]") and has("风险|阻塞") and not has("一周|七天|7天|下周|本周"):
        return "readiness"
    if has(r"发版|发布|上线|迭代|版本") and has(r"风险|情况|完成|一周|本周|下周|七天|7\s*天|最近|计划|进度|清单"):
        return "release"
    if has(r"今天|今日|待办|待处理的工作|我的工作|我有哪些任务|工作清单|我(?:负责|需要处理|还有|待办|手上|名下)?的?(?:ui|测试|开发|研发|设计|验收)?任务") and not has("bug|缺陷"):
        return "today"
    if has(r"bug|缺陷|待我验证|重新激活") and not has("生成|回归测试|排查|根因|测试用例") and (
            not source or has(r"我|情况|状态|查看|查询|多少|哪些|详情|统计")):
        return "bugs"
    if has(r"我的需求|研发进度|研发进展|开发进度|需求列表|跟进需求|何时上线|什么时候上线|什么时候能上线"):
        return "progress"
    if has(r"评估上线条件|上线检查|上线评估|发布评估"):
        return "readiness"
    if source or has(r"用例|测试|回归|覆盖率|覆盖矩阵|验收场景|\bqa\b"):
        return "test"
    if has("产品知识|业务规则|产品规则") and "product" in allowed:
        return "product"
    if previous in TOOLS and (has(FOLLOW) or has(r"^v\d|^第.{1,4}个|^.{1,24}呢[?]?$")):
        return previous
    if has(r"产品规则|业务规则|如何|怎么|退款|退票|转赠|手续费|是什么|是否支持|可以.{1,15}吗|规则|区别"):
        if "product" in allowed:
            return "product"
        if "test" in allowed:
            return "test"
    return "choose"


def advise(q, actor, allowed):
    """Model output can suggest one hand-off, never execute one or inject arguments."""
    try:
        with gateway.track(actor):
            res = gateway.complete(llm.chat_client(), "workspace.intent", temperature=0, max_tokens=120,
                response_format={"type": "json_object"}, messages=[
                    {"role": "system", "content": registry.prompt("workspace.intent")[0]},
                    {"role": "user", "content": q}])
        key = json.loads(res.choices[0].message.content)["intent"]
        if isinstance(key, str) and key in allowed:
            return key
    except HTTPException:
        raise
    except Exception:
        # The gateway meters failed attempts. Always keep the manual choices usable.
        pass
    return None


def clarify(q, allowed, numbered, model, actor):
    candidates = [k for k in ("progress", "test", "product") if k in allowed] if numbered else allowed
    message = ("请选择编号用途。查进度使用研发管理中的需求编号，生成用例使用禅道编号。"
               if numbered else "你想处理哪项工作？请选择一个操作，或补充需求、版本和目标。")
    if model and not numbered:
        suggestion = advise(q, actor, allowed)
        if suggestion:
            candidates = [suggestion] + [k for k in allowed if k != suggestion]
            message = f"模型建议「{TOOLS[suggestion][0]}」。请确认要使用的操作。"
        else:
            message = "模型未能给出可用建议，请直接选择操作。"
    return dict(intent="choose", label="小卡", answer=message, choices=choices(candidates),
                can_classify=not numbered and not model, mode="model" if model and not numbered else "rule")


def prd(db, user, q, library_id, author_only, context):
    if author_only and library_id != 1:
        raise HTTPException(403, "产品角色仅可访问默认资料库")
    docs = feature_specs.list_files(db, library_id, owner_id=user.id if author_only else None)["items"]
    doc_id = context.get("id") if context.get("kind") == "prd" else None
    if doc_id and not re.search("全部|所有|列表|新建|现行", q):
        docs = [d for d in docs if d["id"] == doc_id]
    matched = [d for d in docs if any(s and s in q for s in (d["product"], d["module_name"], d["name"]))]
    if matched:
        docs = matched
    create = bool(re.search("写|起草|新建|创建|撰写|编制|整理一份", q)) and not re.search("怎么|如何|为什么|续写|改写", q)
    tip = "选好产品和模板，核对标题后点「创建并编辑」。可在编辑器中使用「问问小卡」。"
    if "验收" in q:
        tip = "按「前置条件 → 用户操作 → 可观察结果」逐条写验收标准，分别覆盖成功、无权限、边界和重复提交。"
    elif "怎么写" in q or "如何写" in q:
        tip = "先明确目标用户和业务范围，再写主流程、异常分支、权限、验收标准和待确认项。"
    items = [dict(id=d["id"], kind="prd", title=d["name"], detail=" · ".join(filter(None, [
        d["product"], d["module_name"], str(d["updated_at"])[:10]]))) for d in docs[:10]]
    return dict(answer=f"{'匹配' if matched else '当前范围可见'} {len(docs)} 份 PRD。{tip}", items=items, total=len(docs),
                action="new_prd" if create else "", context={} if create or not doc_id else context)


def reviews(db, user, q, library_id, context):
    created = bool(re.search("我发起|我创建", q))
    mine = bool(re.search("待我|我参与|分配给我", q))
    rows = case_reviews.list_reviews(db, library_id=library_id, reviewer=user.username if mine else "",
                                     created_by=user.username if created else "")["items"]
    if "待我" in q:
        rows = [r for r in rows if r["status"] in ("open", "in_progress") and r["counts"]["pending"]]
    create = bool(re.search("组织|发起|创建|新建|拉.{0,5}评审|安排", q)) and not re.search("如何|怎么|我发起|我创建|已发起", q)
    if context.get("kind") == "review" and not (create or mine or created or re.search("所有|全部|列表", q)):
        rows = [r for r in rows if r["id"] == context["id"]]
    else:
        context = {}
    items = [dict(id=r["id"], kind="review", title=r["title"],
                  detail=f'{r["status_label"]} · 待评 {r["counts"]["pending"]}/{r["counts"]["total"]} · 未解决意见 {r["counts"]["open_comments"]}')
             for r in rows[:10]]
    scope = "我发起的" if created else "我参与的" if mine else "当前库"
    return dict(answer=f"{scope}评审单共 {len(rows)} 份。发起时请填写主题，选择评审人和用例，点击「确认发起评审」后才会创建。",
                action="new_review" if create else "", context=context, items=items, total=len(rows))


def respond(db, user, body, *, project_id=0, project_ids=None, discussion=()):
    # Quoted references may describe earlier tools or IDs. Route and query only the new goal.
    q = unicodedata.normalize("NFKC", body.question.split("\n\n【任务参考", 1)[0])
    agents = registry.visible(db, user)
    allowed = available(user, registry.roles(db, user), agents)
    context = body.context.model_dump(exclude_defaults=True)
    previous = context.pop("intent", "")
    intent = body.choice or classify(q, previous, allowed, body.source_kind)
    # A hit is a routing hint only. Keep tools, numbered stories and explicit
    # actions on their normal permission-checked paths. No local text is received.
    if (getattr(body, "local_match", False) and not body.choice and not body.source_kind
            and intent in ("choose", "product", "test")
            and not re.search(r"禅道|#\s*\d|https?://|(?:生成|编写|补充|设计|写|创建|输出|上传|导入|起草).{0,16}"
                              r"(?:用例|测试点|PRD|需求文档)|怎么测|如何测|回归用例", q, re.I)):
        return dict(mode="local", label="项目本地资料", context={},
                    answer="已在本机检索。原文仅在本机展示，继续提问时会重新检索。")
    if (body.skill_ids and not body.choice and not body.source_kind
            and work_skills.is_discussion(q, intent, discussion)):
        return work_skills.analyze(db, user, body, discussion)
    if intent in ("choose", "number"):
        actor = user.username
        db.commit()  # release connection before optional inference
        return clarify(q, allowed, intent == "number", body.use_model, actor)
    if intent not in allowed:
        from .ai_safety import record_event
        record_event(user.username, "home", "denied", "permission")
        raise HTTPException(403, f"当前账号无权使用「{TOOLS[intent][0]}」，请核对业务角色。")
    if previous != intent:
        if {previous,intent} == {"progress","panorama"}:
            pass
        elif previous == "release" and intent == "readiness":
            context.pop("period", None)
        else:
            context = {}
    if project_id and (intent in DELIVERY or intent == "panorama"):
        context["project_id"] = project_id
    _, role, hints = TOOLS[intent]
    if intent == "collaboration":
        data = dict(answer="已打开任务协作。请先核对负责人和进展，再确认登记、提交或催办。"
                    "要启动新协作，请先查研发需求进度或评估版本，再从结果卡片预览。",
                    items=[], total=0, action="collaboration", context={})
    elif intent == "panorama":
        data = story_desk.answer(db,user,q,context,body.library_id)
    elif intent in DELIVERY:
        from . import desk_delivery
        data = desk_delivery.answer(db, user, intent, q, context, project_ids=project_ids)
    elif intent == "prd":
        data = prd(db, user, q, body.library_id, "test" not in allowed, context)
    elif intent == "review":
        data = reviews(db, user, q, body.library_id, context)
    elif intent == "test" and not body.source_kind and (story_id := story_command_id(q)):
        # Old tabs turn a source-less handoff into a free-form chat. Their existing
        # hint buttons can resubmit a canonical Story reference for confirmation.
        hints = [f"分析禅道需求 #{story_id}，编写测试用例"]
        data = dict(answer=f"已识别禅道研发需求 #{story_id}。点击下方指令选择测试方式，尚未创建任务。"
                           "保存手头的工作后刷新页面，下次可以直接使用禅道号。",
                    items=[], total=0, context={})
    else:
        return dict(intent=intent, label=role, mode="handoff")
    data.setdefault("action", "")
    data.update(intent=intent, label=role + " Agent", mode="data", hints=hints)
    if body.skill_ids:
        data["methods"] = work_skills.receipt(body.skill_ids, "data")
    data["context"] = {**data.get("context", {}), "intent":intent}
    return data


def prd_requests(db, user, query, offset, request_id):
    """列表只显示标题与归属，选中时再校验成员身份并读取新建 PRD 所需的摘要。"""
    from . import desk_delivery
    from .delivery import Entry
    if "prd" not in available(user, registry.roles(db, user), registry.visible(db, user)):
        raise HTTPException(403, "当前账号无权编写 PRD")
    teams = {p["id"]: p for p in desk_delivery.projects(db, user)}
    rows = db.query(Entry).filter(Entry.kind == "requests", Entry.project_id.in_(teams))
    text = unicodedata.normalize("NFKC", query).strip()
    if request_id:
        rows = rows.filter(Entry.id == request_id)
    elif text:
        number = re.fullmatch(r"#?\s*([0-9]+)", text)
        if number:
            rows = rows.filter(Entry.id == min(int(number[1]), 2**31 - 1))
        else:
            rows = rows.filter(Entry.fields["title"].as_string().icontains(text, autoescape=True))
    total = rows.count()
    items = []
    for row in rows.order_by(Entry.fields["updated"].as_string().desc().nulls_last(),
                             Entry.id.desc()).offset(offset).limit(30):
        team, data = teams[row.project_id], row.fields
        item = dict(id=row.id, kind="requests", title=data["title"], status=data.get("status", ""),
                    project_id=row.project_id, product=team["product"],
                    project=team["title"] if team["kind"] == "delivery" else "")
        if request_id:
            item.update(description=data.get("description", "")[:500], expected=data.get("expected", "")[:500])
        items.append(item)
    return dict(total=total, items=items)
