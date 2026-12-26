"""Project-local bug intake and guarded transitions for delivery work."""
from copy import copy
from datetime import datetime
from urllib.parse import urlsplit

from fastapi import HTTPException

from .delivery import DEV, Context, require_access
from .delivery_intake import intake

_VERIFY = ("待测试", "待项目验证", "待产品验证", "待线上验证", "待验收")
_PROD = "线上生产"
_SR_IN_TEST = ("测试可启动", "测试中", "测试完毕")


def _has_role(c: Context, uid: int, *roles: str) -> bool:
    return bool(uid and set(roles).intersection(c.roles(uid)))


def _role_owner(c: Context, key: str, role: str) -> int:
    uid = c.p.get(key, 0)
    settings = '产品团队 → 编辑团队' if c.p['kind']=='product' else '项目设置'
    c.check(_has_role(c, uid, role), f"请在「{settings}」中配置有效的{role}")
    return uid


def _reporter(c: Context) -> int:
    shared = c.uid == c.p.get("shared") or "公共账号" in c.roles()
    reporter = c.num("reporter", 0 if shared else c.uid)
    c.check(shared or reporter == c.uid, "个人账号只能以本人名义提交")
    c.check(reporter and reporter != c.p.get("shared") and c.roles(reporter)
            and "公共账号" not in c.roles(reporter), "请选择团队成员作为实际提出人")
    return reporter


def _facts(c: Context, target_version: str = "") -> dict:
    at = c.text("occurred_at", limit=16)
    try:
        minute = datetime.strptime(at, "%Y-%m-%dT%H:%M")
    except ValueError:
        raise HTTPException(422, "发生时间请填写有效日期和时分") from None
    c.check(at == minute.isoformat(timespec="minutes"), "发生时间须精确到分钟")
    screenshot = c.text("screenshot", required=False, limit=1000)
    if screenshot:
        try:
            link = urlsplit(screenshot)
            valid = (link.scheme in ("http", "https") and link.hostname and link.username is None
                     and not any(ch.isspace() for ch in screenshot) and "\\" not in screenshot)
        except ValueError:
            valid = False
        c.check(valid, "请填写不含账号信息的脱敏截图 HTTP(S) 链接")
    severity = c.text("severity", required=False, limit=10) or "一般"
    c.check(severity in ("致命", "严重", "一般", "轻微"), "请选择严重程度")
    end = c.date("end") if c.b.get("end", "") != "" else ""
    actual, expected = c.text("actual"), c.text("expected")
    c.check(actual != expected, "实际结果与预期结果不能相同")
    return dict(
        title=c.text("title", limit=200), priority=c.priority(), severity=severity, end=end,
        type=c.text("type", required=False, limit=50) or "其他",
        occurred_at=at, screenshot=screenshot, impact=c.text("impact", limit=500),
        version=c.text("version", required=not target_version, limit=100) or target_version,
        company=c.text("company", limit=100),
        terminal=c.text("terminal", limit=100), probability=c.text("probability", limit=50),
        steps=c.text("steps"), actual=actual, expected=expected,
    )


def _create(c: Context) -> dict:
    reporter = _reporter(c)
    category, source, environment = c.text("category"), c.text("source"), c.text("environment")
    c.check(category in (_PROD, "非生产", "迭代"), "请选择 Bug 分类")
    module = c.text("module")
    c.check(module in c.p["modules"], "请选择当前工作区的模块")
    story_id, task_id = c.num("story_id"), c.num("task_id")
    story = c.get("stories", story_id) if story_id else None
    if story:
        c.check(story["module"] == module, "模块与关联研发需求不符")
    fixer = 0
    target = None
    if category == _PROD:
        c.check(environment == "生产", "线上生产 Bug 的发生环境须为生产")
        c.check(source in ("项目组", "产品"), "请选择线上 Bug 的提出方")
        if source == "产品":
            c.check(_has_role(c, reporter, "产品"), "产品提出的 Bug 需由产品经理提交")
        else:
            _role_owner(c, "shared", "公共账号")
    else:
        c.check(environment in ("UAT", "测试"), "发生环境须为 UAT 或测试")
        if category == "非生产":
            c.check(source in ("日常", "演示", "联调"), "非生产类仅用于日常、演示、联调")
            c.check(not story or story["status"] not in _SR_IN_TEST, "当前研发需求测试发现的问题请提迭代 Bug")
        else:
            c.check(source == "迭代" and story and task_id, "迭代 Bug 必须关联研发需求和对应开发任务")
            c.check(story["status"] in _SR_IN_TEST and story.get("iteration_id"), "请选择测试阶段的研发需求")
            sprint = c.get("iterations", story["iteration_id"])
            c.check(sprint["status"] == "进行中", "请选择进行中的迭代")
            target = c.get("versions", sprint["version_id"]) if sprint["version_id"] else None
            c.check(c.num("version_id", sprint["version_id"]) == sprint["version_id"], "目标版本与关联迭代不一致，请重新选择需求")
            task = c.get("tasks", task_id)
            c.check(task["story_id"] == story_id and task["type"] in DEV, "请选择本需求的前后端任务")
            fixer = task.get("done_by") or task["assignee"]
            c.check(_has_role(c, fixer, task["type"]), "对应开发任务的执行人已失效，请先核对团队角色")
    c.check(category == "迭代" or not task_id, "请将开发任务关联到迭代 Bug")
    acceptance = category == "非生产" and c.flag("acceptance", False)
    facts = _facts(c, target["title"] if target else "")
    if category == "迭代":
        # A build label can differ from the planned release, but cannot name a different release.
        facts["version_id"] = sprint["version_id"]
        c.check(not any(v["id"] != facts["version_id"] and v["title"].casefold() == facts["version"].casefold()
                        for v in c.all("versions")), "影响版本属于其他版本，请核对关联需求或填写实际测试包号")
    bug = c.add(
        "bugs", **facts, category=category, source=source, environment=environment,
        module=module, story_id=story_id, task_id=task_id, reporter=reporter, acceptance=acceptance,
        status="待修复" if fixer else "待分流", assignee=fixer or _role_owner(c, "lead", "研发负责人"),
        fixer=fixer, qa=0, reopens=0, release_required=category == _PROD, release_version="",
    )
    c.event(bug, "提交 Bug", f"{category} · {environment} · {source} · {bug['status']}")
    return bug


def _eligible_qa(c: Context, bug: dict, uid: int) -> bool:
    return _has_role(c, uid, "测试") and uid != bug["fixer"]


def _fix(c: Context, bug: dict) -> dict:
    c.check(bug["status"] == "待修复" and c.uid == bug["fixer"], "当前步骤不能提交修复")
    c.require(*DEV)
    note = c.text("note", limit=2000)
    prod = bug["category"] == _PROD
    release = prod and c.flag("release_required", True)
    qa = c.p["qa_map"].get(bug["module"], 0)
    if bug["category"] == "迭代":
        qa = next((t["assignee"] for t in c.tasks(bug["story_id"]) if t["type"] == "测试"), qa)
    if not _eligible_qa(c, bug, qa):
        qa = 0
    row = c.update(bug, status="待测试" if qa else "待分流", qa=qa,
                   assignee=qa or _role_owner(c, "lead", "研发负责人"),
                   release_required=release, release_version="", fix_note=note)
    title = "已修复，提交测试" if qa else "已修复，等待负责人指派测试"
    if prod:
        title += "（需发版）" if release else "（无需发版）"
    c.event(row, title, note)
    return row


def _transfer(c: Context, bug: dict) -> dict:
    destination = c.text("destination")
    c.check(destination in ("转需求", "转工单"), "请选择转需求或转工单")
    note = c.text("note", limit=1000)
    # Reuse intake validation, timestamps and events in this transaction. The request
    # payload is local to the second action, while the DB session and ledger are shared.
    child = copy(c)
    child.op = "request_create" if destination == "转需求" else "ticket_create"
    child.b = dict(
        title=bug["title"][:160], reporter=bug["reporter"], expected=bug["expected"],
        customer=bug["company"], priority=bug["priority"], module=bug["module"],
        description=f"来自 Bug #{bug['id']} · {note}\n实际结果：{bug['actual']}"[:4000],
        assignee=c.p["pm"] if destination == "转需求" else c.p["lead"],
        expected_date=bug["end"], end=bug["end"],
    )
    target = intake(child, source_bug=bug)
    c.update(target, bug_id=bug["id"])
    c.event(target, f"由 Bug #{bug['id']} 转入", note)
    field = "request_id" if destination == "转需求" else "ticket_id"
    c.update(bug, status="已关闭", assignee=0, done_at=c.now, resolution=destination, **{field: target["id"]})
    c.event(bug, f"{destination} #{target['id']}", note)
    return bug


def _clarification(c: Context, bug: dict) -> dict:
    # Routing a question never changes the linked task, fixer, or reopening count.
    iteration = bug["category"] == "迭代"
    note = c.text("note", limit=1000)
    if c.op == "bug_clarify":
        if iteration:
            c.check(bug["status"] == "待修复" and bug["fixer"] == c.uid, "仅当前迭代 Bug 修复人可请产品确认")
            c.require(*DEV)
        else:
            c.check(bug["status"] == "待分流" and not bug["fixer"], "仅初次分流时可请产品澄清")
            c.require("研发负责人")
        c.update(bug, status="待产品澄清", assignee=_role_owner(c, "pm", "产品"), question=note, answer="")
        c.event(bug, "请产品确认业务规则" if iteration else "请产品澄清", note)
    else:
        c.check(bug["status"] == "待产品澄清", "请核对澄清状态")
        c.require("产品")
        if iteration:
            c.check(_has_role(c, bug["fixer"], *DEV), "请核对原修复人的团队权限")
            c.update(bug, status="待修复", assignee=bug["fixer"], answer=note)
            c.event(bug, "产品已答复，交回原修复人", note)
        else:
            c.check(not bug["fixer"], "请核对澄清状态")
            c.update(bug, status="待分流", assignee=_role_owner(c, "lead", "研发负责人"), answer=note)
            c.event(bug, "产品已澄清", note)
    return bug


def _assign(c: Context, bug: dict) -> dict:
    c.check(bug["status"] == "待分流", "当前步骤无需分流")
    c.require("研发负责人")
    if not bug["fixer"] and c.op == "bug_transfer":
        return _transfer(c, bug)
    if bug["fixer"]:
        c.check(c.op == "bug_route", "已修复，请指派测试人员")
        qa = c.num("qa")
        c.check(_eligible_qa(c, bug, qa), "请选择修复人以外的测试人员")
        row = c.update(bug, status="待测试", qa=qa, assignee=qa)
        c.event(row, "指派测试", f"测试人员 #{qa}")
    else:
        c.check(c.op == "bug_assign", "请先指派修复人")
        fixer = c.num("fixer")
        c.check(_has_role(c, fixer, *DEV), "请选择团队中的前后端开发人员")
        kind = c.text("type", required=False, limit=50) or bug["type"]
        change = f" · 类型 {bug['type']} → {kind}" if kind != bug["type"] else ""
        row = c.update(bug, status="待修复", fixer=fixer, assignee=fixer, type=kind)
        c.event(row, "指派修复", f"修复人 #{fixer}{change}")
    return row


def _business_owner(c: Context, bug: dict) -> int:
    if bug["source"] == "项目组":
        return _role_owner(c, "shared", "公共账号")
    c.check(_has_role(c, bug["reporter"], "产品"), "请核对提出人的产品经理角色")
    return bug["reporter"]


def _after_pass(c: Context, bug: dict) -> tuple[str, int]:
    if bug["status"] == "待测试":
        if bug["category"] == _PROD:
            stage = "待项目验证" if bug["source"] == "项目组" else "待产品验证"
            return stage, _business_owner(c, bug)
        if bug["acceptance"]:
            c.check(c.roles(bug["reporter"]), "请核对提出人的团队权限")
            return "待验收", bug["reporter"]
    if bug["status"] in ("待项目验证", "待产品验证"):
        if bug["release_required"]:
            return "待发版", _role_owner(c, "release", "发版")
        return "待线上验证", _business_owner(c, bug)
    return "已关闭", 0


def _verify(c: Context, bug: dict) -> dict:
    stage = bug["status"]
    c.check(stage in _VERIFY and c.text("stage") == stage, "验证步骤已变化，请刷新后重新操作")
    if stage == "待测试":
        c.check(_eligible_qa(c, bug, c.uid) and bug["qa"] == c.uid, "仅指定测试人员可验证，修复人不能自验")
    elif stage == "待验收":
        c.check(c.uid == bug["reporter"], "请由实际提出人验收")
    else:
        c.check(c.uid == _business_owner(c, bug), "请由对应产品经理或团队公共账号验证")
    env = c.text("environment")
    if bug["category"] == _PROD and stage != "待线上验证":
        c.check(env in ("测试", "UAT"), "发版前请在测试或 UAT 环境验证")
    else:
        c.check(env == bug["environment"], f"请在原环境（{bug['environment']}）验证")
    passed = c.flag("passed")
    note = c.text("note", limit=2000)
    evidence = c.text("evidence", required=not passed, limit=1000)
    if passed:
        status, assignee = _after_pass(c, bug)
        row = c.update(bug, status=status, assignee=assignee, done_at=c.now if not assignee else "")
    else:
        c.check(_has_role(c, bug["fixer"], *DEV), "请核对原修复人的团队权限")
        row = c.update(bug, status="待修复", assignee=bug["fixer"], reopens=bug["reopens"] + 1,
                       failure_note=note, failure_evidence=evidence)
    result = "通过" if passed else "未通过，重新激活"
    detail = note + (f"\n证据：{evidence}" if evidence else "")
    c.event(row, f"{stage[1:]}{result}（{env}）→ {row['status']}", detail)
    return row


def _release(c: Context, bug: dict) -> dict:
    c.check(bug["status"] == "待发版" and bug["release_required"], "完成测试与业务验证后才能登记发版")
    c.require("发版")
    version, note = c.text("version", limit=100), c.text("note", limit=2000)
    row = c.update(bug, status="待线上验证", assignee=_business_owner(c, bug),
                   release_version=version, released_at=c.now, released_by=c.uid)
    c.event(row, "登记发版，等待线上验证", f"{version} · {note}")
    return row


def handle(c: Context) -> dict:
    if c.op == "bug_create":
        return _create(c)
    bug = c.get("bugs")
    # Ownership is a business constraint even when the caller is an administrator.
    require_access(c.uid == bug["assignee"] and c.roles())
    if c.op in ("bug_clarify", "bug_answer"):
        return _clarification(c, bug)
    if c.op in ("bug_assign", "bug_route", "bug_transfer"):
        return _assign(c, bug)
    if c.op == "bug_fix":
        return _fix(c, bug)
    if c.op == "bug_verify":
        return _verify(c, bug)
    if c.op == "bug_release":
        return _release(c, bug)
    raise HTTPException(422, "不支持的 Bug 操作")
