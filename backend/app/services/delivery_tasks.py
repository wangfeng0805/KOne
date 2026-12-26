"""Delivery tasks, progress entries, QA gates and acceptance rework."""
from fastapi import HTTPException

from ..models import User
from .delivery import DEV, Context, can_qa, check, check_plan, plans, require_access


def _new(c: Context, story: dict, kind: str, **fields) -> dict:
    if kind in story.get("skip_lanes", []):
        c.update(story, skip_lanes=[x for x in story["skip_lanes"] if x != kind])
    row = c.add("tasks", story_id=story["id"], type=kind, status="未开始", done_by=0,
                assigned_by=c.uid, spent=0, remaining=fields["estimate"], changes=0, result="", **fields)
    c.event(row, "创建任务", f"{row['title']} · 指派给 #{row['assignee']} · 预计 {row['estimate']} 小时")
    return row


def _plan(c: Context, story: dict, sprint: dict, row: dict | None) -> dict:
    kind = row["type"] if row else c.text("type")
    check(kind in (*DEV, "UI", "测试", "产品验收"), "请选择正确的任务类型")
    if kind == "UI":
        require_access("UI" in c.roles() and (not row or row["assignee"] == c.uid))
        check(story["ui"], "此需求无需 UI 设计")
    else:
        c.require("研发负责人")

    tasks = c.tasks(story["id"])
    if row:
        check(row["status"] != "已完成", "已完成任务不可调整")
        check("story_id" not in c.b and "type" not in c.b, "任务不能变更所属需求或任务类型")
    else:
        check(story["status"] in ("待拆分", "开发中", "测试可启动"), "技术评审通过后、测试开始前方可拆分任务")
        check(kind != "产品验收", "创建测试任务时自动生成产品验收任务")
        check(kind in DEV or all(t["type"] != kind for t in tasks), f"此需求已有{kind}任务")

    assignee = c.num("assignee")
    role = "产品" if kind == "产品验收" else kind
    check(role in c.roles(assignee), f"请选择具有{role}角色的团队成员")
    if kind == "UI":
        check(assignee == c.uid, "UI 任务请由设计师本人领取")
    if kind == "产品验收":
        check(assignee == c.p["pm"], "产品验收须由指定的产品经理负责")
    if row and (row["status"] != "未开始" or row["spent"]):
        check(assignee == row["assignee"], "已开始的任务不能更换执行人")

    if row and row.get("tracking_plan_id") and assignee != row["assignee"]:
        receiver = c.db.get(User, assignee)
        check(receiver and can_qa(c.db, receiver),
              "任务已跟踪测试计划，请选择有平台测试权限的执行人，或由原执行人先取消跟踪")

    start, end = c.date("start"), c.date("end")
    check(sprint["start"] <= start <= end <= sprint["end"], "任务起止日期须在迭代周期内")
    if row and kind in ("测试", "产品验收"):
        other = next(t for t in tasks if t["type"] == ("测试" if kind == "产品验收" else "产品验收"))
        check(end >= other["end"] if kind == "产品验收" else end <= other["end"], "产品验收截止日期不能早于测试截止日期")
    size = c.text("size")
    check(size in ("大", "中", "小", "微"), "请选择任务规模")
    prefix = f"【{kind}】"
    title = c.text("title", limit=150).removeprefix(prefix).strip()
    check(title, "请填写任务名称")
    fields = dict(title=prefix + title, size=size, priority=c.priority(), start=start, end=end,
                  estimate=c.hours("estimate"), assignee=assignee)
    if row:
        if not row["spent"]:
            fields["remaining"] = fields["estimate"]
        if assignee != row["assignee"]:
            fields["assigned_by"] = c.uid
        changes = [f"{label} {row[key]} → {fields[key]}" for key, label in (
            ("title", "名称"), ("assignee", "执行人"), ("priority", "优先级"), ("size", "规模"),
            ("start", "开始"), ("end", "截止"), ("estimate", "预计工时")) if row[key] != fields[key]]
        if changes:
            c.update(row, **fields, changes=row["changes"] + 1)
            c.event(row, "调整任务", " · ".join(changes))
        return row
    row = _new(c, story, kind, **fields)
    if kind == "测试":
        _new(c, story, "产品验收", title="【产品验收】" + story["title"], size="微",
             priority=row["priority"], start=end, end=end, estimate=1, assignee=c.p["pm"])
    return row


def _restart(c: Context, row: dict, action: str, reason: str) -> None:
    # The previous hours and hand-off remain in the ledger. New work must be logged.
    c.update(row, status="未开始", remaining=row["estimate"], done_at="", done_by=0,
             result="", changes=row["changes"] + 1)
    c.event(row, action, reason)


def _confirm(c: Context, row: dict) -> dict:
    require_access("产品" in c.roles())
    check(row["type"] == "UI" and row["status"] == "待设计确认", "只可确认已提交的 UI 设计")
    note = c.text("note")
    if c.flag("passed"):
        c.update(row, status="已完成", done_at=c.now, done_by=row["assignee"])
        c.event(row, "产品确认设计", note)
    else:
        _restart(c, row, "设计退回修改", note)
    return row


def _return(c: Context, story: dict, row: dict) -> dict:
    check(row["type"] == "产品验收", "仅产品验收任务可退回开发")
    dev = c.get("tasks", c.num("task_id"))
    check(dev["story_id"] == story["id"] and dev["type"] in DEV and dev["status"] == "已完成",
          "请选择同一需求下已完成的开发任务")
    qa = next(t for t in c.tasks(story["id"]) if t["type"] == "测试")
    note = c.text("note")
    _restart(c, dev, "验收退回，重新开发", note)
    _restart(c, qa, "验收退回，等待重新测试", note)
    _restart(c, row, "验收退回开发", f"任务 #{dev['id']} · {note}")
    return row


def _log(c: Context, row: dict) -> dict:
    hours, remaining = c.hours("hours"), c.hours("remaining", allow_zero=True)
    note = c.text("note")
    c.add("logs", task_id=row["id"], story_id=row["story_id"], hours=hours, remaining=remaining,
          title=row["title"], note=note, assignee=row["assignee"])
    c.update(row, status="进行中", spent=round(row["spent"] + hours, 2), remaining=remaining)
    c.event(row, f"登记 {hours} 小时，剩余 {remaining} 小时", note)
    return row


def _track(c: Context, story: dict, row: dict) -> dict:
    """Early visibility only. Formal plan binding still occurs at test completion."""
    check(row["type"] == "测试", "仅测试任务可以跟踪计划")
    require_access(can_qa(c.db, c.user))
    check(not story.get("plan_id"), "已正式关联的计划不可更换或取消")
    pid = c.num("plan_id", None)
    if pid:
        check(plans(c.db, pid), "请选择进行中或已完成的测试计划")
    previous = row.get("tracking_plan_id", 0)
    check(previous != pid, "跟踪计划未变化")
    c.update(row, tracking_plan_id=pid)
    c.event(row, "跟踪测试计划" if pid else "取消跟踪测试计划",
            f"{'#' + str(previous) if previous else '无'} → {'#' + str(pid) if pid else '无'}")
    return row


def _finish(c: Context, story: dict, row: dict) -> dict:
    check(row["status"] == "进行中", "请先登记本次工时和进展")
    result = c.text("result")
    kind = row["type"]
    if kind == "测试":
        check(not c.blocked(story["id"]), "请先验证并关闭当前需求的所有迭代 Bug")
        existing = story.get("plan_id", 0)
        tracked = row.get("tracking_plan_id", 0)
        plan_id = c.num("plan_id", existing or tracked)
        if plan_id or tracked or existing:
            require_access(can_qa(c.db, c.user))
        check(not tracked or plan_id == tracked, "如需更换或取消跟踪计划，请先在测试总览调整")
        check(not existing or existing == plan_id, "复测时请继续使用已关联的测试计划")
        if plan_id:
            check_plan(c.db, plan_id)
            c.update(story, plan_id=plan_id)
            if tracked:
                c.update(row, tracking_plan_id=0)
    else:
        check("plan_id" not in c.b, "仅测试任务可关联测试计划")
    if kind == "产品验收":
        check_plan(c.db, story.get("plan_id", 0))
    if kind == "UI":
        c.update(row, status="待设计确认", remaining=0, result=result)
        c.event(row, "提交设计，等待产品确认", result)
    else:
        c.update(row, status="已完成", remaining=0, result=result, done_at=c.now, done_by=c.uid)
        title = {"测试": "测试完成", "产品验收": "产品验收通过"}.get(kind, "开发完成")
        c.event(row, title, result)
    return row


def task(c: Context) -> dict:
    row = None if c.op == "task_create" else c.get("tasks")
    story = c.get("stories", row["story_id"] if row else c.num("story_id"))
    check(story["iteration_id"], "请先安排需求所属迭代")
    sprint = c.get("iterations", story["iteration_id"])
    check(sprint["status"] != "已完成", "迭代已完成，不能变更任务")
    if c.op in ("task_create", "task_edit"):
        return _plan(c, story, sprint, row)
    check(sprint["status"] == "进行中", "请先启动迭代")
    if c.op == "task_confirm":
        return _confirm(c, row)
    # Administrative privileges do not allow posting effort or results for a colleague.
    require_access(c.uid == row["assignee"])
    check(row["status"] in ("未开始", "进行中"), "此任务当前不能登记进度或提交结果")
    if c.op == "task_track_plan":
        return _track(c, story, row)
    if row["type"] == "测试":
        check(story["status"] in ("测试可启动", "测试中"), "请等待开发完成和设计确认")
    if row["type"] == "产品验收":
        check(story["status"] == "测试完毕" and not c.blocked(story["id"]), "请先完成测试并关闭迭代 Bug")
    if c.op == "task_return":
        return _return(c, story, row)
    if c.op == "task_log":
        return _log(c, row)
    if c.op == "task_finish":
        return _finish(c, story, row)
    raise HTTPException(422, "不支持的任务操作")
