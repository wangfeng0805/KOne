"""Build the demo's delivery history with the same transitions as the workbench."""
from datetime import datetime, timedelta
from types import SimpleNamespace

from ..models import EnterpriseSource, FeaturePrdRevision, Operation
from ..services import collaboration, delivery as rd, delivery_evidence, delivery_patrol


_ROLES = {
    "pm": ["产品"],
    "qa": ["测试", "发版"],
    "pmo": ["项目组", "项目管理员", "发版"],
    "dev": ["研发负责人", "前端C", "前端B", "后端"],
    "admin": ["项目管理员", "项目组", "研发负责人", "发版"],
}


class _Workspace:
    def __init__(self, db, users, library, today, spec, customer, release, project="", due=0, uat=""):
        self.db, self.users, self.today = db, users, today
        self.customer, self.module, self.release = customer, spec.module_name, release
        self.ids = {key: user.id for key, user in users.items()}
        body = dict(op="project_create" if project else "product_create", title=project or "日常研发",
                    product=spec.product, library_id=library.id, pm=self.ids["pm"], lead=self.ids["dev"],
                    release=self.ids[release], roles={str(self.ids[k]): roles for k, roles in _ROLES.items()},
                    modules=[self.module], qa_map={self.module: self.ids["qa"]})
        if project:
            body.update(customer=customer, project_status="进行中", plan_start=self.day(-24),
                        plan_end=self.day(due), scope=spec.name, uat=uat,
                        milestones=f"{self.day(-12)} 方案评审\n{self.day(-3)} 联调提测\n{self.day(due)} 交付验收")
        self.project = rd.configure(rd.Context(db, users["admin"], body), None)
        db.flush()
        teams = dict(admin="平台运维", dev="交易研发", pm="产品设计", pmo="项目交付", qa="质量保障")
        for name, team in teams.items():
            member = dict(op="member_update", revision=self.project.revision, id=self.ids[name],
                          team=team, region="华东", leader=name == "dev")
            rd.update_member(rd.ProjectRequest(db, users["admin"], member, self.project), self.project)
        db.flush()

    def day(self, offset):
        return (self.today + timedelta(days=offset)).isoformat()

    def act(self, actor, offset, op, **fields):
        command = rd.Context(self.db, self.users[actor], dict(op=op, revision=self.project.revision, **fields),
                             self.project)
        command.now = f"{self.day(offset)}T10:00:00"
        self.project.revision += 1
        result = rd.apply_entry(command)
        # The delivery timeline uses Beijing wall time, the operation log stores UTC.
        self.db.add(Operation(actor=actor, action="研发管理", target=f"{self.project.id}/{result['id']}",
                              detail=op, created_at=datetime.fromisoformat(command.now) - timedelta(hours=8)))
        self.db.flush()
        return result["id"]

    def request(self, actor, at, title, goal, expected, due):
        return self.act(actor, at, "request_create", title=title, description=goal, expected=expected,
                        customer=self.customer, category="体验优化", expected_date=self.day(due))

    def evidence(self, story, test_at, criteria, cases):
        # Attach evidence before finishing the QA task. A later edit to a criterion will
        # invalidate the binding, as it would when an actual tester repeats this flow.
        user = self.users["qa"]
        ctx = rd.Context(self.db, user, dict(op="read", revision=self.project.revision), self.project)
        row = ctx.get("stories", story)
        args = (self.db, user, ctx.p, row, ctx.tasks(story))
        report = dict(revision=ctx.p["revision"], round_id=row.get("review_round_id"), restricted=False)
        at = f"{self.day(test_at)}T12:00:00"
        delivery_evidence.attach(*args, report, None, at)
        if not cases:
            command = dict(revision=report["evidence_revision"], ordinals=list(range(1, len(criteria) + 1)),
                           execution_id=0, reference=f"UAT-{story}-01",
                           result="测试环境实测通过，" + "；".join(criteria))
            delivery_evidence.attach(*args, report, command, at)
            return
        # Only bind explicitly named successful runs. The remaining criterion is an
        # intentional gap for the failed seat release and the untested coupon expiry.
        runs = {row["title"]: row["execution_id"] for row in report["executions"]}
        for ordinal, name in enumerate(cases, 1):
            if ordinal > 1:
                delivery_evidence.attach(*args, report, None, at)
            command = dict(revision=report["evidence_revision"], ordinals=[ordinal],
                           execution_id=runs[name], reference="", result=criteria[ordinal - 1])
            delivery_evidence.attach(*args, report, command, at)

    def cycle(self, version, due, title, goal, criteria, design, *, reporter="pmo", stage="testing",
              plan=None, spec=None, cases=()):
        """One sprint with a traceable request, review, work log and release decision."""
        end = due - 1
        finished = stage in ("released", "ready")
        at = min(-2, end - 2)
        start = at - 6
        vid = self.act("pm", start - 5, "version_create", title=version, date=self.day(due), goal=goal)
        sprint = self.act("pm", start - 5, "iteration_create", title=title + "专项", goal=goal,
                          version_id=vid, start=self.day(start), end=self.day(end))
        rid = self.request(reporter, start - 5, title, goal, criteria[0], due)
        self.act("pm", start - 4, "request_review", id=rid, decision="通过", note=goal)
        story = self.act("pm", start - 4, "story_create", request_id=rid, iteration_id=sprint, title=title,
                         description=goal, criteria="\n".join(criteria), module=self.module)
        refs = {}
        if spec:
            revision = (self.db.query(FeaturePrdRevision).filter_by(feature_id=spec.id)
                        .order_by(FeaturePrdRevision.id.desc()).first())
            refs = dict(library_id=spec.library_id, prd_revisions=[dict(feature_id=spec.id,
                        revision_id=revision.id, expected_updated_at=spec.updated_at)])
        reviewer = "admin" if spec else "dev"
        self.act("pm", start - 3, "story_submit", id=story, prd=goal, **refs)
        self.act(reviewer, start - 2, "story_review", id=story, passed=True, note="范围确认，按验收清单逐项回归。")
        if spec:
            # Only the two fictional PRDs are opened to the product Q&A workspace.
            self.db.get(EnterpriseSource, spec.promoted_source_id).allow_product = True
        self.act(reviewer, start - 1, "story_design", id=story, design=design)
        self.act(reviewer, start - 1, "story_tech", id=story, passed=True, note="方案通过，保留灰度开关和回滚脚本。")
        dev = self.act("dev", start, "task_create", story_id=story, type="后端", title=title + "服务实现",
                       assignee=self.ids["dev"], start=self.day(start), end=self.day(at - 1), estimate=12, size="中")
        qa = self.act("dev", start, "task_create", story_id=story, type="测试", title=title + "验收回归",
                      assignee=self.ids["qa"], start=self.day(at), end=self.day(end), estimate=6, size="中")
        self.act("dev", start, "iteration_start", id=sprint)
        self.act("dev", start + 1, "task_log", id=dev, hours=6, remaining=6, note=design)
        if stage == "developing":
            self.act("dev", -1, "comment", id=dev, note="联调环境等待更新，已请项目组协调。")
        else:
            self.act("dev", at - 1, "task_log", id=dev, hours=6, remaining=0, note="单测及接口联调通过")
            self.act("dev", at - 1, "task_finish", id=dev, result=version + " 已部署至测试环境")
            if plan:
                self.act("qa", at, "task_track_plan", id=qa, plan_id=plan.id)
            self.act("qa", at, "task_log", id=qa, hours=6 if finished else 4, remaining=0 if finished else 2,
                     note="核对主流程及边界条件，已登记测试结果。")
            self.evidence(story, at, criteria, cases)
        if finished:
            self.act("qa", at + 1, "task_finish", id=qa, result="验收项全部覆盖，无遗留缺陷。")
            tasks = self.db.query(rd.Entry).filter_by(project_id=self.project.id, kind="tasks")
            acceptance = next(t.id for t in tasks if t.fields["story_id"] == story and t.fields["type"] == "产品验收")
            self.act("pm", at + 1, "task_log", id=acceptance, hours=1, remaining=0, note=criteria[0])
            self.act("pm", at + 1, "task_finish", id=acceptance, result="产品验收通过，已确认灰度范围。")
            self.act("dev", at + 2, "iteration_finish", id=sprint, note="回归完成，下期提前准备边界数据。")
            if stage == "released":
                data = delivery_patrol.inspect(self.db, [self.project.data()], self.ids[self.release])
                token = next(v["evidence_token"] for v in data["projects"][0]["versions"] if v["id"] == vid)
                self.act(self.release, due, "version_release", id=vid, confirm_release=True,
                         evidence_token=token, note="灰度观察通过，已全量开放" + title)
        return vid, story, dev

    def bug(self, actor, version, title, steps, expected, impact, *, linked=None, production=False):
        if linked:
            _, story, task = linked
            fields = dict(category="迭代", source="迭代", environment="UAT", story_id=story, task_id=task)
        elif production:
            fields = dict(category="线上生产", source="产品", environment="生产")
        else:
            fields = dict(category="非生产", source="联调", environment="UAT", acceptance=True)
        severe = production or bool(linked)
        return self.act(actor, -1, "bug_create", title=title, module=self.module, company=self.customer,
                        priority=1 if severe else 2, severity="严重" if severe else "一般", type="功能",
                        occurred_at=self.day(-1) + "T09:10", terminal="微信小程序", probability="必现",
                        version=version, steps=steps, actual=title, expected=expected, impact=impact,
                        end=self.day(1), **fields)

    def collaborate(self, version):
        collaboration.preview(self.db, self.users["pmo"], self.project.id, "versions", version, self.project.revision)


def seed(db, users, library, today, plans, specs):
    seats, coupons = plans
    seat_prd, coupon_prd = specs
    tickets = _Workspace(db, users, library, today, seat_prd, seats.customer, "admin")
    members = _Workspace(db, users, library, today, coupon_prd, coupons.customer, "pmo")
    theatre = _Workspace(db, users, library, today, seat_prd, seats.customer, "pmo",
                         seats.project.split("/")[-1], -1, "两台设备同时抢座，核对第 300 秒的余票变化。")
    mall = _Workspace(db, users, library, today, coupon_prd, coupons.customer, "qa",
                      coupons.project.split("/")[-1], 7, "验收整单退款、部分退款与过期券的处理。")

    # A published baseline for each product makes historical throughput and release notes available.
    tickets.cycle("V3.1.0", -8, "选座图无障碍提示", "改善小屏幕上已售座位的辨识度",
                  ["已售座位同时展示图标和文字", "读屏可播报座位号和状态"],
                  "座位状态映射为无障碍标签，复用售票接口。", stage="released")
    members.cycle("V2.5.0", -5, "券包按有效期排序", "让会员优先看到即将到期的优惠",
                  ["有效券按到期时间升序排列", "已失效券移入历史列表"],
                  "以有效期及券编号作为分页游标，避免同日到期券重复展示。", stage="released")
    # The two PRDs and the corresponding plan are shared with the product and QA demos.
    lock = theatre.cycle(seats.version, 3, seat_prd.name, "保留座位 5 分钟，避免超时未支付订单占用库存",
                         ["锁座后倒计时从 05:00 开始", "同一座位并发请求只有一人成功", "未付款满 300 秒自动释放"],
                         "由服务端写入锁的到期时间，定时释放前二次检查支付状态。",
                         plan=seats, spec=seat_prd, cases=("单座锁定后倒计时", "两个账号争抢同一座位"))
    refund = mall.cycle(coupons.version, 3, coupon_prd.name, "明确退款后消费券是否回到券包",
                        ["整单退款成功且未到期时恢复原券", "部分退款不自动退券", "退回券到期后结算不可勾选"],
                        "退款成功事件按流水号去重，再校验整单标识和原券有效期。",
                        reporter="admin", plan=coupons, spec=coupon_prd,
                        cases=("有效期内整单退款", "部分退款不自动退券"))
    # Different stages let a presenter compare a blocked, due-soon and ready release in one week.
    tickets.cycle("V3.1.1", 2, "轮椅座入口提示", "展示可用无障碍入口及入场指引",
                  ["轮椅座详情展示最近入口", "无专用入口时显示人工服务点"],
                  "扩展场馆座位属性，缺少映射时读取服务点。", stage="developing", reporter="admin")
    members.cycle("V2.5.1", 1, "到期提醒去重", "避免同一会员连续收到相同到期提醒",
                  ["同一张券每天只提醒一次", "已核销券不再触发提醒"],
                  "会员编号、券编号和日期组成唯一键。", stage="ready")
    members.cycle("V2.6.1", 6, "券包历史筛选", "按核销或过期筛选历史消费券",
                  ["只显示符合筛选条件的券", "清空筛选后展示全部历史"],
                  "在券包接口按状态过滤后分页。", stage="ready", reporter="admin")

    bug = theatre.bug("qa", seats.version, "未支付座位到第 315 秒才释放", "锁定 B01，等待 300 秒后换账号选座",
                      "第 300 秒可重新锁座", "余票被继续占用，阻塞高峰场次验收", linked=lock)
    theatre.act("dev", -1, "bug_fix", id=bug, note="缩短定时释放任务扫描间隔。")
    theatre.act("qa", 0, "bug_verify", id=bug, stage="待测试", environment="UAT", passed=False,
                note="并发下仍有延迟，需复查缓存同步。", evidence="复测记录 B01，T+300 秒仍返回已锁定。")
    prod = members.bug("pm", "V2.5.0", "券包跨日后仍展示已过期券", "保持券包打开至次日，切回前台",
                       "跨日重新校准有效期", "顾客到店后才发现券不可用", production=True)
    members.act("dev", -1, "bug_assign", id=prod, fixer=users["dev"].id)
    # Capture a real risk decision before the handoff so the patrol view has a
    # follow-up, and a changed status to review after the patch reaches QA.
    status = delivery_patrol.inspect(db, [members.project.data()], users["dev"].id)
    decision = next(d for d in status["projects"][0]["decisions"] if d["target_id"] == prod)
    delivery_patrol.decide(db, members.project, users["dev"], SimpleNamespace(
        key=decision["key"], token=decision["token"], choice="优先修复", note="切回前台时刷新券状态，安排跨日复测。"))
    members.act("dev", 0, "bug_fix", id=prod, note="切回前台时以服务端时间重新加载列表。")
    display = theatre.bug("pmo", seats.version, "首排座位提示被刘海遮挡", "小屏设备选中第一排座位",
                          "座位详情完整可见", "影响客户验收演示")
    theatre.act("dev", -1, "bug_assign", id=display, fixer=users["dev"].id)
    theatre.act("dev", -1, "bug_fix", id=display, note="提示框改用安全区高度定位。")
    theatre.act("qa", 0, "bug_verify", id=display, stage="待测试", environment="UAT",
                passed=True, note="两种分辨率均可完整显示。")
    mall.bug("admin", coupons.version, "退款页返回后券包角标未刷新", "在退款详情页返回券包",
             "返回即刷新可用数量", "会员需要手动刷新才能看到退回的券")
    checked = mall.bug("qa", "V2.5.0", "历史券详情标题换行截断", "打开长名称券详情",
                       "完整展示券名", "难以区分同系列券")
    mall.act("dev", -1, "bug_assign", id=checked, fixer=users["dev"].id)
    mall.act("dev", -1, "bug_fix", id=checked, note="标题容器随内容增高。")
    mall.act("qa", 0, "bug_verify", id=checked, stage="待测试", environment="UAT",
             passed=True, note="复核长标题已完整展示。")
    mall.act("qa", 0, "bug_verify", id=checked, stage="待验收", environment="UAT",
             passed=True, note="确认满足联调要求。")

    # Product and technical reviewers have work outside ongoing sprints as well.
    for workspace, title, goal, criteria, review in (
        (tickets, "亲子座位关联", "儿童票与陪同票须同排相邻", "无相邻座时提示换场次", "请补充儿童票退票后相邻座释放规则。"),
        (members, "消费券延期审批", "客服按活动范围申请延期", "仅授权人员可以审批", ""),
    ):
        req = workspace.request("pmo", -4, title, goal, criteria, 15)
        workspace.act("pm", -3, "request_review", id=req, decision="通过", note="进入方案评审。")
        story = workspace.act("pm", -2, "story_create", request_id=req, title=title, description=goal,
                              criteria=criteria, module=workspace.module)
        workspace.act("pm", -1, "story_submit", id=story, prd=goal)
        if review:
            workspace.act("dev", 0, "story_review", id=story, passed=False, note=review)
    tickets.request("pmo", -6, "同场次连座推荐", "多人购票时优先推荐相邻座位", "支持连续 2 至 4 座", 14)
    pending = members.request("admin", -3, "家庭共享优惠券", "家庭成员需要共享活动券",
                              "发券前可指定共享对象", 20)
    members.act("pm", -2, "request_review", id=pending, decision="待讨论", note="需确认共享额度及退券归属。")
    for workspace, owner, title, expected in (
        (theatre, "admin", "恢复支付沙箱回调", "支付成功通知可达，解除锁座用例阻塞"),
        (mall, "pmo", "协调跨日退款验收窗口", "与门店确认验收人员并提供时间安排"),
    ):
        workspace.act("qa", -1, "ticket_create", type="配置", title=title, description=expected,
                      expected=expected, customer=workspace.customer, assignee=users[owner].id, end=workspace.day(0))

    theatre.collaborate(lock[0])
    mall.collaborate(refund[0])
    projects = [w.project.data() for w in (tickets, members, theatre, mall)]
    delivery_patrol.inspect(db, projects, users["admin"].id, persist=True)
