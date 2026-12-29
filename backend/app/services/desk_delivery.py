"""Read-only delivery cards for the main assistant. No prompts, writes or plan identities."""
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import timedelta

from ..models import User
from . import delivery_patrol as patrol
from .delivery import DEV, Entry, Project
from .delivery_bugs import _VERIFY
from .delivery_risk import assess


_KINDS = {
    "progress": (*patrol.KINDS, "requests"),
    "panorama": (*patrol.KINDS, "requests"),
    "release": patrol.KINDS,
    "readiness": patrol.KINDS,
    "bugs": ("bugs",),
    "today": (*patrol.KINDS, "requests", "tickets"),
}
_LABELS = dict(requests="用户需求", stories="研发需求", tasks="任务", bugs="Bug",
               tickets="工单", versions="版本", iterations="迭代")
_FOCUS = {"progress": {"requests", "stories"}, "readiness": {"versions"},
          "release": {"versions"}, "bugs": {"bugs"}, "today": set(_LABELS)}
_BUG_FILTERS = {
    "verify": ("待我验证", "待我验证|我待验证|我验证|我复测|我回归"),
    "reported": ("我提出", "我(?:提出|提交|创建|报告|提的)"),
    "reopened": ("重开且未关闭", "重开|重新激活"),
    "open": ("相关且未关闭", "未关|没关|未解决|没解决|未处理|没处理|未完"),
    "mine": ("待我处理", "指派给我|分给我|待我处理|待我修复|我负责"),
    "related": ("与我相关", "全部|所有|相关"),
}
_LIMIT = 20


def projects(db, user):
    """Same membership as GET /api/delivery. Raw settings stay on the server."""
    return [p.data() for p in db.query(Project).order_by(Project.id)
            if user.role == "admin" or str(user.id) in p.settings["roles"]]


def _team_name(p):
    return p["product"] if p["kind"] == "product" else p["title"]


def _card(project, kind, row, detail):
    return dict(project_id=project["id"], project=_team_name(project), kind=kind,
                id=row["id"], title=row["title"], detail=detail)


def _scope(teams, text, context):
    pid = context.get("project_id")
    if pid and not any(p["id"] == pid for p in teams):
        return []
    named = [p for p in teams if _team_name(p).casefold() in text]
    if named:
        longest = max(len(_team_name(p)) for p in named)
        return [p for p in named if len(_team_name(p)) == longest]
    return [p for p in teams if not pid or p["id"] == pid]


def _load(db, teams, intent):
    """Scope the query to permitted projects before loading any entries."""
    rows = defaultdict(lambda: defaultdict(list))
    ids = [p["id"] for p in teams]
    records = db.query(Entry.project_id, Entry.kind, Entry.id, Entry.fields).filter(
        Entry.project_id.in_(ids), Entry.kind.in_(_KINDS[intent])).order_by(Entry.id)
    plan_ids = set()
    for pid, kind, eid, fields in records:
        # Older ledgers can lack display fields. Keep the record in totals and
        # show the missing information explicitly rather than guessing a state.
        row = dict(fields, id=eid)
        row["title"] = fields.get("title") or f"未命名{_LABELS.get(kind, '事项')} #{eid}"
        row["status"] = fields.get("status") or "状态待核对"
        rows[pid][kind].append(row)
        if kind in ("stories", "tasks") and intent in ("readiness", "release", "today", "panorama"):
            key = "plan_id" if kind == "stories" else "tracking_plan_id"
            if fields.get(key):
                plan_ids.add(fields[key])
    if intent in ("readiness", "release", "panorama", "today"):
        patrol.delivery_evidence.annotate(db, rows)
    return rows, patrol._plan_counts(db, plan_ids, lock=False)


def _index(rows, key="id"):
    return {row[key]: row for row in rows}


def _group(rows, key):
    result = defaultdict(list)
    for row in rows:
        result[row.get(key)].append(row)
    return result


def _window(text, context, today):
    monday = today - timedelta(days=today.weekday())
    periods = {
        "past": ("过去|前七天|前7天", today - timedelta(days=6)),
        "upcoming": ("未来|接下来|近一周|近七天|近7天|最近", today),
        "this_week": ("本周|这周|本星期", monday),
        "next_week": ("下周|下星期|下一周", monday + timedelta(days=7)),
        "last_week": ("上周|上星期|上一周", monday - timedelta(days=7)),
    }
    for label, (pattern, start) in periods.items():
        if re.search(pattern, text):
            return label, start
    previous = context.get("period", "")
    key = previous if previous in periods else "upcoming"
    return key, periods[key][1]


def _focus(intent, text, context, rows):
    """Explicit object references override a previous turn. Never use fuzzy numeric IDs."""
    kinds = _FOCUS[intent]
    if re.fullmatch(r"\d{1,10}\??", text):
        return {int(text.rstrip("?"))}
    ref = re.search(r"(?:#|(?:sr|ur|bug|需求|版本)(?:编号|id)?\s*[-:]?\s*)(\d+)(?![.\d])", text)
    if ref:
        return {int(ref[1])}
    entries = [r for data in rows.values() for kind in kinds for r in data[kind]]
    if intent in ("readiness", "release"):
        tag = re.search(r"(?<![a-z0-9])(?:v\d+[a-z0-9._-]*|\d+(?:\.\d+)+)(?![a-z0-9])", text)
        if tag:
            return {v["id"] for v in entries if v["title"].casefold().lstrip("v") == tag[0].rstrip(".").lstrip("v")}
    matches = [r for r in entries if len(r["title"]) >= 2 and r["title"].casefold() in text]
    if matches:
        longest = max(len(r["title"]) for r in matches)
        return {r["id"] for r in matches if len(r["title"]) == longest}
    if intent == "bugs" and any(re.search(pattern, text) for _, pattern in _BUG_FILTERS.values()):
        return None
    if re.search(r"全部|所有|我的需求|只看|过去|最近|未来|一周|本周|上周|下周|星期|近7\s*天|近七天|今天|今日|逾期", text):
        return None
    if context.get("kind") in kinds and context.get("id"):
        return {context["id"]}
    return None


def _bugs(project, data, uid, focus, scope):
    for b in data["bugs"]:
        mine = b.get("assignee") == uid
        reported = uid in (b.get("creator"), b.get("reporter"))
        if not (mine or reported or uid in (b.get("qa"), b.get("fixer"))):
            continue
        if focus is not None and b["id"] not in focus:
            continue
        opened = b["status"] != "已关闭"
        reopened = b.get("reopens", 0)
        if not dict(related=True, reported=reported, mine=mine, verify=mine and b["status"] in _VERIFY,
                    open=opened, reopened=opened and reopened > 0)[scope]:
            continue
        severity = b.get("severity", "未分级")
        item = _card(project, "bugs", b, f"{b['status']} · {severity} · 重开 {reopened} 次")
        yield dict(item, severity=severity, opened=opened, reopened=bool(reopened))


def _pending(tasks, names):
    pending = [t for t in tasks if t["status"] != "已完成"]
    if not pending:
        return "没有未完成任务" if tasks else "尚未拆分任务"
    examples = "、".join(f"#{t['id']} {t['title']}（{names.get(t.get('assignee')) or '待确认'}）"
                        for t in pending[:5])
    more = f"等 {len(pending)} 项" if len(pending) > 5 else ""
    return f"未完成任务 {examples}{more}"


def _progress(project, data, uid, focus, names, show_tasks):
    iterations = _index(data["iterations"])
    versions = _index(data["versions"])
    requests = _index(data["requests"])
    tasks = _group(data["tasks"], "story_id")
    bugs = _group([b for b in data["bugs"] if b.get("category") == "迭代" and b["status"] != "已关闭"], "story_id")
    linked = set()

    def mine(row):
        return any(row.get(k) == uid for k in ("assignee", "reporter", "creator"))

    for story in data["stories"]:
        sid = story["id"]
        parents = {story.get("request_id"), *story.get("linked_request_ids", [])}
        linked.update(parents)
        work = tasks[sid]
        if focus is not None:
            if sid not in focus and not parents.intersection(focus):
                continue
        elif not (mine(story) or any(mine(requests.get(i, {})) for i in parents)
                  or any(t.get("assignee") == uid for t in work)):
            continue
        it = iterations.get(story.get("iteration_id"), {})
        version = versions.get(it.get("version_id"))
        date = "未排定发布版本"
        if version:
            date = (f"{version['title']} 实际发布 {version.get('done_at', '')[:10] or '未记录'}"
                    if version["status"] == "已发布" else f"{version['title']} 目标发布 {version['date']}")
        elif it.get("promised"):
            date += f"（迭代承诺交付 {it['promised']}）"
        pending = [t for t in work if t["status"] != "已完成"]
        labels = [story["status"], date, f"任务完成 {len(work)-len(pending)}/{len(work)}" if work else "未拆任务",
                  f"迭代 Bug 未关闭 {len(bugs[sid])}"]
        owners = dict.fromkeys(names.get(r.get("assignee")) for r in [story, *pending, *bugs[sid]])
        if show_tasks:
            labels.append(_pending(work, names))
        if any(owners):
            labels.append("当前跟进 " + "、".join(n for n in owners if n))
        yield _card(project, "stories", story, " · ".join(labels))
    for rid, request in requests.items():
        if rid in linked or not (rid in focus if focus is not None else mine(request)):
            continue
        yield _card(project, "requests", request, f"用户需求 · {request['status']} · 未拆分研发需求，未排定发布版本")


def _versions(project, risk, focus, start, data, names, show_tasks):
    iterations = _group(data["iterations"], "version_id")
    stories = {s["id"]: s.get("iteration_id") for s in data["stories"]}
    tasks = defaultdict(list)
    for task in data["tasks"]:
        tasks[stories.get(task.get("story_id"))].append(task)
    for v in risk["versions"]:
        if focus is not None and v["id"] not in focus:
            continue
        if start and not (start.isoformat() <= v["date"] < (start + timedelta(days=7)).isoformat()):
            continue
        issues = "、".join(f"{i['title']}（{len(i['ids'])}）" for i in v["issues"])
        detail = (f"{v['level']} · 目标发布 {v['date']} · {v['iterations']} 个迭代 · 任务完成 {v['done']}/{v['tasks']}"
                  f" · 需求验收 {v['accepted']}/{v['stories']} · 迭代 Bug 未关闭 {v['bugs']} · {issues or '未发现发布阻断'}")
        sprints = iterations[v["id"]]
        for it in sprints[:5]:
            work = tasks[it["id"]]
            done = sum(t["status"] == "已完成" for t in work)
            detail += f" · {it['title']}（{it['status']}，任务 {done}/{len(work)}）"
        if len(sprints) > 5:
            detail += "，其余迭代见版本详情"
        if show_tasks:
            detail += " · " + _pending([t for it in sprints for t in tasks[it["id"]]], names)
        yield dict(_card(project, "versions", v, detail), level=v["level"], date=v["date"],
                   tasks=v["tasks"], done=v["done"])


def _todos(p, data, uid, risk, plans, today, text, focus):
    """Actionable records in 研发管理. Mirror delivery.js without pending patrol decisions."""
    stories = _index(data["stories"])
    iterations = _index(data["iterations"])
    grouped = _group(data["stories"], "iteration_id")
    work = _group(data["tasks"], "story_id")
    blocked = {b.get("story_id") for b in data["bugs"] if b.get("category") == "迭代" and b["status"] != "已关闭"}
    roles = p["roles"].get(str(uid), [])
    ready = {v["id"] for v in risk["versions"] if v["level"] != "受阻"}

    def accepted(s):
        plan = plans.get(s.get("plan_id"))
        passed = not s.get("plan_id") or (plan and plan["total"] and plan["passed"] == plan["total"])
        return (s["status"] == "已验收" and s["id"] not in blocked and passed and
                all(t["status"] == "已完成" for t in work[s["id"]]))

    def actionable(kind, row):
        status = row["status"]
        if status in ("已完成", "已发布", "已关闭", "已拒绝", "已解决", "已拆分", "已验收"):
            return None
        if kind == "tasks":
            story = stories.get(row.get("story_id"), {})
            if iterations.get(story.get("iteration_id"), {}).get("status") != "进行中":
                return None
            if status == "待设计确认":
                return status if uid == p.get("pm") else None
            if row.get("type") == "测试" and story["status"] not in ("测试可启动", "测试中"):
                return None
            if row.get("type") == "产品验收" and (story["status"] != "测试完毕" or story["id"] in blocked):
                return None
        if kind == "iterations":
            if uid == p.get("lead") and grouped[row["id"]]:
                if status == "未开始":
                    return "待启动迭代"
                if all(map(accepted, grouped[row["id"]])):
                    return "待完成迭代"
            return None
        if kind == "versions":
            if uid == p.get("release") and "发版" in roles and row["id"] in ready:
                return "待发版"
            return None
        if kind == "stories":
            if status == "待拆分" and not row.get("iteration_id"):
                return "待安排迭代" if uid == p.get("pm") else None
            if status == "开发中":
                lanes = {t.get("type") for t in work[row["id"]]}
                if uid == p.get("lead") and (not lanes.intersection(DEV) or "测试" not in lanes):
                    return "待补充任务"
                return None
            if status in ("测试可启动", "测试中", "测试完毕"):
                return None
        if kind == "requests" and status == "待认领":
            return status if "产品" in roles else None
        if kind == "bugs" and uid == row.get("reporter") and status in ("待项目验证", "待线上验证"):
            return status
        return status if row.get("assignee") == uid else None

    lanes = next((types for pattern, types in (("ui|设计任务", {"UI"}), ("开发任务|研发任务", DEV),
                  ("测试任务", {"测试"}), ("验收任务", {"产品验收"})) if re.search(pattern, text)), None)
    for kind, label in _LABELS.items():
        for row in data[kind]:
            if focus is not None and row["id"] not in focus:
                continue
            if lanes and (kind != "tasks" or row.get("type") not in lanes):
                continue
            status = actionable(kind, row)
            if not status:
                continue
            due = row.get("end") or row.get("date") or row.get("review_due") or ""
            if "逾期" in text and (not due or due >= today):
                continue
            detail = f"{label} · {status}"
            if due:
                detail += f" · {'逾期' if due < today else '截止'} {due}"
            yield dict(_card(p, kind, row, detail), due=due)


def _summary(intent, cards, scope, start, today):
    total = len(cards)
    if intent == "bugs":
        cards.sort(key=lambda c: (not c["opened"], c["severity"] not in ("致命", "严重"), -c["id"]))
        levels = Counter(c["severity"] for c in cards)
        counts = "、".join(f"{k} {n}" for k, n in levels.items())
        return (f"{_BUG_FILTERS[scope][0]}的 Bug 共 {total} 个，未关闭 {sum(c['opened'] for c in cards)} 个，"
                f"曾重开 {sum(c['reopened'] for c in cards)} 个。" + counts)
    if intent == "progress":
        prefix = "本次查询" if scope == "specific" else "与我相关"
        return (f"{prefix}的需求共 {total} 条。目标发布取自关联版本，实际发布以发版登记为准。"
                if total else "未找到匹配的本地需求，请核对团队和研发管理中的需求编号。")
    if intent == "today":
        cards.sort(key=lambda c: c["due"] or "9999-12-31")
        late = sum(bool(c["due"]) and c["due"] < today.isoformat() for c in cards)
        return f"{today} 研发管理匹配待办 {total} 项，已逾期 {late} 项。按截止日期排序，巡检决策另见数字员工巡检。"
    cards.sort(key=lambda c: c["date"])
    label = ""
    if start:
        label = f"目标发布日期 {start} 至 {start + timedelta(days=6)}（北京时间）。"
    if not total:
        return label + "未找到匹配的计划中版本，请核对版本名称和团队。"
    levels = Counter(c["level"] for c in cards)
    status = "、".join(f"{k} {n}" for k, n in levels.items())
    return (label + f"计划中版本 {total} 个，{status}。任务完成 {sum(c['done'] for c in cards)}/{sum(c['tasks'] for c in cards)}。"
            "按当前发布检查汇总，实际发版仍需发版人确认。")


def answer(db, user, intent, question, context=None):
    """Only return displayable fields. Team roles are checked afresh on every turn."""
    context = context or {}
    text = unicodedata.normalize("NFKC", question).casefold().strip()
    if intent in ("progress", "bugs") and re.search(r"禅道|zentao|chandao|story-?view-|bug-view-", text):
        return dict(answer="禅道编号与研发管理中的本地编号不通用。请使用本地编号或名称查询，避免误用同号记录。",
                    items=[], total=0, context={})
    if intent == "release" and re.search(
            r"\d{4}[-/年]\d|\d{1,2}月|下月|本月|上月|(?<!\d)(?!7\s*天)\d+\s*天|(?:两|三|四|五|六|八|九|十)天", text):
        return dict(answer="当前按目标发布日期查询，支持近一周、过去一周、本周、上周或下周。请指定其中一个范围。",
                    items=[], total=0, context={})
    teams = _scope(projects(db, user), text, context)
    if not teams:
        return dict(answer="当前没有可查看的对应研发工作区，请核对团队成员权限。", items=[], total=0, context={})
    rows, plans = _load(db, teams, intent)
    today = patrol.now().date()
    focus = _focus(intent, text, context, rows)
    scope, start = "", None
    result_context = {}
    if len(teams) == 1:
        result_context["project_id"] = teams[0]["id"]
    if intent == "bugs":
        previous = context.get("filter")
        scope = next((k for k, (_, pattern) in _BUG_FILTERS.items() if re.search(pattern, text)),
                     previous if previous in _BUG_FILTERS else "related")
        result_context["filter"] = scope
    if intent == "release":
        result_context["period"], start = _window(text, context, today)
    members = {}
    show_tasks = bool(re.search("未完成|没完成|哪些任务|剩余任务|卡在|谁负责|任务明细|任务清单", text))
    if intent == "progress":
        scope = "specific" if focus is not None else "related"
    if intent == "progress" or show_tasks:
        uids = {int(uid) for p in teams for uid in p["roles"]}
        members = {u.id: u.display_name or u.username for u in db.query(
            User.id, User.display_name, User.username).filter(User.id.in_(uids))}
    cards = []
    for p in teams:
        data = rows[p["id"]]
        names = {int(uid): members.get(int(uid)) for uid in p["roles"]} if members else {}
        if intent == "progress":
            cards.extend(_progress(p, data, user.id, focus, names, show_tasks))
        elif intent == "bugs":
            cards.extend(_bugs(p, data, user.id, focus, scope))
        else:
            risk = assess(p, data, plans, today)
            if intent == "today":
                cards.extend(_todos(p, data, user.id, risk, plans, today.isoformat(), text, focus))
            else:
                cards.extend(_versions(p, risk, focus, start, data, names, show_tasks))
    summary = _summary(intent, cards, scope, start, today)
    if len(cards) > _LIMIT:
        summary += f" 仅展示前 {_LIMIT} 项，可指定团队或编号缩小范围。"
    if len(cards) == 1 and intent != "today":
        item = cards[0]
        result_context.update(project_id=item["project_id"], id=item["id"], kind=item["kind"])
    return dict(answer=summary, items=cards[:_LIMIT], total=len(cards), context=result_context)
