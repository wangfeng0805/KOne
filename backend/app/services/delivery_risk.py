"""Read-only evidence for a workspace. Only delivery_work can authorize a release."""
from collections import defaultdict
from datetime import date

from . import delivery_evidence as proof


def _late(row: dict, today: str) -> bool:
    return row["status"] != "已完成" and bool(row.get("end")) and row["end"] < today


def _metrics(stories, tasks, iterations, bugs, today):
    open_tasks = [t for t in tasks if t["status"] != "已完成"]
    open_bugs = [b for b in bugs if b["status"] != "已关闭"]

    def hours(rows, key):
        return round(sum(row.get(key) or 0 for row in rows), 2)

    return dict(
        stories=len(stories), accepted=sum(s["status"] in ("已验收", "已发布") for s in stories),
        tasks=len(tasks), done=len(tasks) - len(open_tasks), testing=sum(t.get("type") == "测试" for t in open_tasks),
        estimate=hours(tasks, "estimate"), spent=hours(tasks, "spent"), remaining=hours(open_tasks, "remaining"),
        late_tasks=sum(_late(t, today) for t in open_tasks),
        iterations=len(iterations), late_iterations=sum(_late(i, today) for i in iterations),
        bugs=len(open_bugs), critical=sum(b.get("severity") in ("致命", "严重") for b in open_bugs),
    )


def _version(version, iterations, stories, tasks, bugs, plans, today):
    # Follow current iteration membership, not a bug's original version or its free-text test build.
    today_iso = today.isoformat()
    days = (date.fromisoformat(version["date"]) - today).days
    pending = [s for s in stories if s["status"] != "已验收"]
    unfinished = [t for t in tasks if t["status"] != "已完成"]
    issues = []

    def issue(code, bad, kind, rows, title, advice):
        # Do not include QA plan identifiers, names or execution data, even for the release owner.
        ids = sorted(r["id"] for r in rows)
        if ids:
            issues.append(dict(code=code, bad=bad, title=title, advice=advice, kind=kind, ids=ids))

    def failed(pid):
        plan = plans.get(pid)
        return pid and (not plan or not plan["total"] or plan["passed"] != plan["total"])

    # Mirror version_release and verify_release. An absent optional plan passes check_plan.
    if not iterations:
        issue("no_iteration", True, "versions", [version], "未关联迭代", "请产品或研发负责人将交付迭代关联到此版本。")
    elif not stories:
        issue("no_story", True, "versions", [version], "无研发需求", "请核对迭代关联，将待交付需求排入对应迭代。")
    issue("iteration_open", True, "iterations", (i for i in iterations if i["status"] != "已完成"),
          "迭代未完成", "完成需求验收后，由产品或研发负责人填写复盘并完成迭代。")
    issue("story_pending", True, "stories", pending,
          "研发需求未验收", "核对需求的开发和测试进展，测试完毕后请产品经理验收。")
    issue("task_open", True, "tasks", unfinished,
          "任务未完成", "请执行人核对剩余工作并提交结果，待确认的设计需产品确认。")
    issue("bug_open", True, "bugs", bugs,
          "迭代 Bug 未关闭", "请修复人和测试人员完成修复、回归及关闭。")
    issue("plan_failed", True, "stories", (s for s in stories if failed(s.get("plan_id"))),
          "关联计划未通过校验", "请测试人员核对原计划是否有效，确保至少一条有效用例且全部通过。")

    issue("evidence_missing", True, "stories", (s for s in stories if s.get("_evidence", {}).get("missing")),
          "缺少验收依据", "请测试执行人在需求全景 → 验收依据登记执行记录或人工核验。例外发布须单独说明。")
    issue("evidence_stale", True, "stories", (s for s in stories if s.get("_evidence", {}).get("stale")),
          "验收依据失效", "核对最新评审、测试范围和执行修订，复测后更新依据。例外发布须单独说明。")

    # Provisional tracking and calendar warnings never introduce new release gates.
    issue("tracking_failed", False, "tasks", (t for t in unfinished if failed(t.get("tracking_plan_id"))),
          "跟踪计划未通过校验", "请测试执行人在测试总览核对跟踪计划与复测结果。")
    issue("task_late", False, "tasks", (t for t in unfinished if _late(t, today_iso)),
          "任务逾期", "和执行人核对剩余工时，确认是否需要协调人手。")
    issue("iteration_late", False, "iterations", (i for i in iterations if _late(i, today_iso)),
          "迭代延期", "请研发负责人核实剩余工作与阻塞项，和产品确认交付安排。")
    if days < 0:
        issue("past_due", False, "versions", [version], "已过目标发布日期", "请产品和发版人核对实际交付安排并同步延期影响。")
    elif days <= 3:
        issue("due_soon", False, "versions", [version], "临近目标发布日期", "请发版人核对发布窗口和回归清单。")

    level = "受阻" if any(i["bad"] for i in issues) else "关注" if issues else "就绪"
    extra = {}
    if not stories or all("_stamp" in s for s in stories):
        extra.update(evidence=proof.aggregate(stories), evidence_token=proof.token(version["id"], stories))
    return dict(**extra, id=version["id"], title=version["title"], date=version["date"], days=days, level=level,
                stories=len(stories), accepted=len(stories) - len(pending), iterations=len(iterations),
                tasks=len(tasks), done=len(tasks) - len(unfinished), bugs=len(bugs), issues=issues)


def assess(project: dict, data: dict[str, list[dict]], plans: dict[int, dict], today: date) -> dict:
    """Evaluate one authorized workspace against live active/completed plans and today's Beijing date."""
    def local(kind):
        return [r for r in data.get(kind, ()) if r.get("project_id", project["id"]) == project["id"]]

    stories, tasks, iterations, bugs = (local(k) for k in ("stories", "tasks", "iterations", "bugs"))
    metrics = _metrics(stories, tasks, iterations, bugs, today.isoformat())
    # Index once instead of rescanning all entries for every version.
    by_version, by_iteration, by_story, open_bugs = (defaultdict(list) for _ in range(4))
    for it in iterations:
        by_version[it.get("version_id")].append(it)
    for story in stories:
        by_iteration[story.get("iteration_id")].append(story)
    for task in tasks:
        by_story[task.get("story_id")].append(task)
    for bug in bugs:
        if bug.get("category") == "迭代" and bug["status"] != "已关闭":
            open_bugs[bug.get("story_id")].append(bug)

    versions = []
    for version in local("versions"):
        if version["status"] != "计划中":
            continue
        its = by_version[version["id"]]
        scope = [s for it in its for s in by_iteration[it["id"]]]
        work = [t for s in scope for t in by_story[s["id"]]]
        defects = [b for s in scope for b in open_bugs[s["id"]]]
        versions.append(_version(version, its, scope, work, defects, plans, today))
    versions.sort(key=lambda v: (v["date"], v["id"]))
    return dict(metrics=metrics, versions=versions, evidence=proof.aggregate(stories))
