"""Read-only next steps for local delivery records. Domain commands remain authoritative."""
from collections import defaultdict
from datetime import date

from fastapi import HTTPException
from sqlalchemy.orm import load_only

from ..models import User
from . import delivery as rd
from .delivery_patrol import KINDS, _plan_counts


def _due(value):
    try:
        return date.fromisoformat(value).isoformat()
    except (ValueError, TypeError):
        return ""


def _title(row):
    return row.get("title") or f"未命名事项 #{row['id']}"


class _Handoffs:
    def __init__(self, db, project):
        self.db = db
        self.team = project.data()
        roles = self.team.get("roles", {})
        ids = [int(i) for i in roles if str(i).isdecimal()]
        users = db.query(User).options(load_only(User.id, User.role)).filter(User.id.in_(ids))
        self.members = {u.id: u for u in users}
        self.can_test = {}
        self.rows = defaultdict(dict)
        self.related = defaultdict(list)
        plans = set()
        entries = db.query(rd.Entry.kind, rd.Entry.id, rd.Entry.fields).filter(
            rd.Entry.project_id == project.id, rd.Entry.kind.in_(KINDS)).order_by(rd.Entry.id)
        for kind, eid, fields in entries:
            row = dict(fields, id=eid)
            self.rows[kind][eid] = row
            if kind == "bugs" and (row.get("category") != "迭代" or row.get("status") == "已关闭"):
                continue
            if kind in ("tasks", "bugs"):
                self.related[kind, row.get("story_id")].append(row)
            pid = row.get("plan_id") if kind == "stories" else row.get("tracking_plan_id")
            if isinstance(pid, int) and pid:
                plans.add(pid)
        self.counts = _plan_counts(db, plans, lock=False)
        self.by_version = defaultdict(list)
        self.by_iteration = defaultdict(list)
        for item in self.rows["iterations"].values():
            self.by_version[item.get("version_id")].append(item)
        for item in self.rows["stories"].values():
            self.by_iteration[item.get("iteration_id")].append(item)

    def add(self, key, kind, row, role, owner, *, action="", due=None, ops=None, roles=None):
        """Only current, named members get actionable steps. Never route to an arbitrary peer."""
        if row.get("dispatch_mark"):
            self.issues.append(f"#{row['id']} 已标记「{row['dispatch_mark']}」，暂停跟进，原流程限制仍生效。")
            return
        assigned = self.team.get("roles", {}).get(str(owner), [])
        if (owner not in self.members or "公共账号" in assigned or owner == self.team.get("shared")
                or not set(roles or (role,)).intersection(assigned)):
            self.issues.append(f"#{row['id']} 请核对{role}处理人及团队岗位。")
            return
        key = f"{key}:{row['id']}"
        self.steps[key] = dict(key=key, kind=kind, id=row["id"], role=role, owner_id=owner,
                               title=action + " · " + _title(row) if action else _title(row),
                               due=_due(row.get("end") if due is None else due), ops=ops or [])
        if kind == "tasks" and ops:
            self.steps[key]["task_type"] = row["type"]

    def plan_passed(self, story, pid):
        if not pid:
            return True
        counts = self.counts.get(pid, {})
        if counts.get("total") and counts["passed"] == counts["total"]:
            return True
        self.issues.append(f"需求 #{story['id']} 关联测试计划未通过校验，请由测试人员核对。")
        return False

    def defect(self, bug):
        status = bug.get("status")
        owner = bug.get("assignee")
        if status == "待修复":
            if bug.get("fixer", owner) != owner:
                self.issues.append(f"Bug #{bug['id']} 修复人与指派人不符。")
                return
            self.add("fix", "bugs", bug, "研发", owner, action=status, roles=rd.DEV)
        elif status == "待测试":
            if bug.get("qa", owner) != owner or bug.get("fixer") == owner:
                self.issues.append(f"Bug #{bug['id']} 请核对验证人，修复人不能自验。")
                return
            self.add("verify", "bugs", bug, "测试", owner, action=status)
        elif status in ("待产品澄清", "待分流"):
            role = "产品" if status == "待产品澄清" else "研发负责人"
            self.add("route", "bugs", bug, role, owner, action=status)
        elif status in ("待产品验证","待项目验证","待线上验证","待发版") and bug.get("category")=="线上生产":
            if status == "待发版":
                self.add("release-bug","bugs",bug,"发版",owner,action=status)
            elif bug.get("source") == "项目组":
                self.issues.append(f"Bug #{bug['id']} 请由公共账号在原业务页完成{status[1:]}。")
            elif owner != bug.get("reporter"):
                self.issues.append(f"Bug #{bug['id']} 请核对产品验证人。")
            else:
                step = "online-bug" if status == "待线上验证" else "confirm-bug"
                self.add(step,"bugs",bug,"产品",owner,action=status)
        else:
            self.issues.append(f"请在 Bug 管理核对 #{bug['id']} 当前处理阶段。")

    def task(self, task, *, can_finish=True):
        kind, status = task.get("type"), task.get("status")
        if kind == "UI" and status == "待设计确认":
            self.add("confirm", "tasks", task, "产品", self.team.get("pm"), action="确认设计")
            return
        if status not in ("未开始", "进行中"):
            self.issues.append(f"请核对任务 #{task['id']} 当前状态。")
            return
        role = "产品" if kind == "产品验收" else kind
        if type(task.get("spent")) not in (int, float):
            self.issues.append(f"任务 #{task['id']} 缺少有效工时记录，请先核对。")
            return
        ops = ["task_log"]
        if can_finish and status == "进行中":
            ops.append("task_finish")
        self.add("task", "tasks", task, role, task.get("assignee"), ops=ops)

    def story(self, story, sprint):
        sid, status = story["id"], story.get("status")
        pm, lead = self.team.get("pm"), self.team.get("lead")
        if status in rd.INITIAL:
            if status in ("草稿", "产品退回"):
                role, roles = "产品", ("产品",)
            elif status in ("技术退回", "待技术设计"):
                role, roles = "技术设计", ("研发负责人", *rd.DEV)
            else:
                role, roles = "研发负责人", ("研发负责人",)
            self.add("story-" + status, "stories", story, role, story.get("assignee"), roles=roles,
                     action=status, due=story.get("review_due"))
            return
        if not sprint:
            self.add("schedule", "stories", story, "产品", pm, action="安排迭代")
            return
        if sprint.get("status") == "未开始":
            self.add("start", "iterations", sprint, "研发负责人", lead,
                     action="启动迭代", due=sprint.get("start"))
            return
        if sprint.get("status") != "进行中" or status not in ("待拆分", "开发中", "测试可启动", "测试中", "测试完毕"):
            self.issues.append(f"请核对需求 #{sid} 和所在迭代的阶段。")
            return

        tasks, bugs = self.related["tasks", sid], self.related["bugs", sid]
        for bug in bugs:
            self.defect(bug)
        lanes = {row.get("type"): row for row in tasks}
        missing = []
        if not set(rd.DEV).intersection(lanes):
            missing.append("开发")
        if "测试" not in lanes:
            missing.append("测试")
        if missing:
            action = "补充" + "、".join(missing) + "任务"
            self.issues.append(f"需求 #{sid} 待{action}。")
            self.add("split", "stories", story, "研发负责人", lead, action=action, due=sprint.get("end"))
        if story.get("ui") and "UI" not in lanes:
            self.issues.append(f"需求 #{sid} 缺少 UI 任务，请设计师在原页面领取。")
            missing.append("UI")
        for row in tasks:
            if row.get("type") in (*rd.DEV, "UI") and row.get("status") != "已完成":
                self.task(row)
                missing.append(row["type"])
        if missing:
            return
        qa, acceptance = lanes["测试"], lanes.get("产品验收")
        if not acceptance:
            self.issues.append(f"需求 #{sid} 缺少配套的产品验收任务，请先核对。")
        if status in ("测试可启动", "测试中") and qa.get("status") != "已完成":
            tracked, bound = qa.get("tracking_plan_id"), story.get("plan_id")
            valid = self.plan_passed(story, bound or tracked)
            if tracked or bound:
                tester = self.members.get(qa.get("assignee"))
                if tester and tester.id not in self.can_test:
                    self.can_test[tester.id] = rd.can_qa(self.db, tester)
                if not tester or not self.can_test[tester.id] or (tracked and bound and tracked != bound):
                    self.issues.append(f"需求 #{sid} 请核对测试计划和执行权限。")
                    valid = False
            self.task(qa, can_finish=valid and not bugs and bool(acceptance))
        elif status == "测试完毕" and qa.get("status") == "已完成" and not bugs and acceptance:
            if acceptance.get("assignee") != pm:
                self.issues.append(f"需求 #{sid} 请核对产品验收人与产品经理配置。")
            else:
                self.task(acceptance, can_finish=self.plan_passed(story, story.get("plan_id")))
        elif not bugs:
            self.issues.append(f"请核对需求 #{sid} 和关联任务的状态。")

    def version(self, version, iteration_only=False):
        sprints = [version] if iteration_only else self.by_version[version["id"]]
        if not sprints:
            self.issues.append("版本尚未关联迭代。")
            self.add("link", "versions", version, "产品", self.team.get("pm"), action="关联迭代", due=version.get("date"))
            return
        ready = True
        for sprint in sprints:
            group = self.by_iteration[sprint["id"]]
            if not group:
                self.issues.append(f"迭代 #{sprint['id']} 尚未安排研发需求。")
                self.add("plan", "iterations", sprint, "产品", self.team.get("pm"), action="安排研发需求")
                ready = False
                continue
            accepted = True
            for story in group:
                sid = story["id"]
                if story.get("status") != "已验收":
                    self.story(story, sprint)
                    accepted = False
                elif (self.related["bugs", sid] or
                      any(t.get("status") != "已完成" for t in self.related["tasks", sid])):
                    self.issues.append(f"需求 #{sid} 仍有未关闭的迭代 Bug 或未完成的任务。")
                    accepted = False
                elif not self.plan_passed(story, story.get("plan_id")):
                    # A failed bound plan can outlive a completed iteration. Never guess the reviewer.
                    qa = next((t for t in self.related["tasks", sid] if t.get("type") == "测试"), None)
                    member = self.members.get(qa.get("assignee")) if qa else None
                    if member and rd.can_qa(self.db,member):
                        self.add("retest","tasks",qa,"测试",member.id,action="复核正式测试计划",due=version.get("date"))
                    else:
                        self.issues.append(f"需求 #{sid} 请核对测试执行人及用例库权限。")
                    accepted = False
            if accepted and sprint.get("status") == "进行中":
                self.add("finish", "iterations", sprint, "研发负责人", self.team.get("lead"), action="完成迭代复盘")
            if not accepted or sprint.get("status") != "已完成":
                ready = False
        if ready and not iteration_only:
            self.add("release", "versions", version, "发版", self.team.get("release"),
                     action="确认发布", due=version.get("date"))

    def derive(self, kind, target_id):
        target = self.rows[kind][target_id]
        self.steps, self.issues = {}, []
        complete = target.get("status") == "已发布" or (kind == "stories" and target.get("status") == "已验收")
        if kind == "bugs":
            complete = target.get("status") == "已关闭"
        elif kind == "iterations":
            complete = target.get("status") == "已完成"
        if not complete:
            if self.team.get("project_status") == "已关闭":
                self.issues.append("项目已关闭，停止跟进。")
            elif kind == "bugs":
                self.defect(target)
            elif kind == "iterations":
                self.version(target, iteration_only=True)
            elif kind == "stories":
                self.story(target, self.rows["iterations"].get(target.get("iteration_id")))
            elif target.get("status") == "计划中":
                self.version(target)
            else:
                self.issues.append("请核对版本当前状态。")
        return dict(title=_title(target), complete=complete, steps=list(self.steps.values()), issues=self.issues)


def plan_many(db, project: rd.Project, targets) -> dict:
    """Reconcile active collaborations using a single project snapshot."""
    requested = dict.fromkeys(targets)
    if not requested:
        return {}
    snapshot = _Handoffs(db, project)
    return {(kind, eid): snapshot.derive(kind, eid) for kind, eid in requested
            if kind in ("stories", "versions", "bugs", "iterations") and eid in snapshot.rows[kind]
            and (kind != "bugs" or snapshot.rows[kind][eid].get("category")=="线上生产")}


def plan(db, project: rd.Project, kind: str, target_id: int) -> dict:
    """Call after checking project access. Reads no records outside its delivery workspace."""
    if kind not in ("stories", "versions", "bugs", "iterations"):
        raise HTTPException(422, "请选择有效的协作目标")
    target = (kind, target_id)
    result = plan_many(db, project, [target])
    if not result:
        raise HTTPException(404, "当前工作区未找到指定的协作目标")
    return result[target]
