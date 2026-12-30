"""Synthetic requirements, searchable source material and reporting history for the demo."""
from datetime import datetime, time, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from ..ai_platform import billing, tracing
from ..ai_platform.spaces import bind
from ..models import (
    ArchiveDocument, BusinessRule, EnterpriseSource, FeaturePrdComment, FeaturePrdLike,
    FeatureSpec, FeatureSpecDocument, GenerationJob, Module, Operation, RuleVersion,
    Run, SupportTicket, TicketJob, TraceEvent, UserRequirement, WorkEvent,
)
from ..models.knowledge import ArchivePolicyBinding, KnowledgePolicy, PrdFile
from ..models.platform import EvaluationSummary, HomeItem
from ..services import enterprise, feature_prd
from ..services.ai_safety import SecurityEvent


def seed(db, users, library, today):
    """The delivery workflow will review and publish the two current PRD revisions."""
    now = datetime.combine(today, time(1), tzinfo=timezone.utc)
    space = bind(db, library.id)
    specs = [
        _feature(
            db, users, space, now, code=8601, product="星港票务", module="在线选座", version="V3.2.0",
            project="星光剧院票务升级", request="购票倒计时与余票同步", name="选座锁座与超时释放", rule="SEAT-LOCK",
            background="观众在选座后需要留出支付时间，剧院希望未付款的座位能及时回到售票池。",
            summary="星港票务锁座有效期为 5 分钟。以服务端锁座成功时间为准，超时未支付自动释放座位。",
            workflow="锁座成功后倒计时从 05:00 开始。刷新页面或断网重连沿用原截止时间。\n"
                     "同一场次同一座位只能锁定给一位观众。支付成功后转为已售，超时任务不得释放已售座位。",
            checks="第 299 秒其他用户仍不可选，第 300 秒未支付的座位恢复可售。\n"
                   "同一笔支付成功通知重复送达时只出票一次。",
            question="用户切换设备重新进入订单，倒计时会重置吗？",
            reply="不会。新设备要从服务端取回原订单的剩余时间。",
        ),
        _feature(
            db, users, space, now, code=8602, product="青禾会员", module="消费券", version="V2.6.0",
            project="青禾商场会员改造", request="退款后查看原券去向", name="会员消费券与退款退券", rule="COUPON-REFUND",
            background="会员希望退款后知道消费券能否再次使用，客服需要统一解释过期券和部分退款。",
            summary="青禾会员消费券仅在整单退款成功且原券仍在有效期内时退回。部分退款不自动退券。",
            workflow="支付核销消费券后，退款申请中或退款失败均保留已核销状态。\n"
                     "退款成功时检查原券截止时间，过期不补发。退回原领取账号，沿用原有效期。",
            checks="整单退款成功后，券包中仅恢复一张原券。重复回调不得多退。\n"
                   "退款发起时未过期、到账时已过期，券保持不可用。",
            question="申请时原券有效，退款到账时已过期，是否延长有效期？",
            reply="不延长。以退款成功时刻为准，已经过期的券不补发。",
        ),
    ]
    # The read-only learning view accepts standard catalog products only.
    _manual(db, space, now, "会员系统", "会员360", "会员系统 · 优惠券核销与退回",
            "会员系统的优惠券由领取账号持有，其他账号不能代用。下单时核对有效期、门槛与适用门店。\n"
            "整单退款成功后有效券退回原账号，部分退款不自动退券。退回不会改变原券到期时间。")
    _activity(db, users, now)
    _security_samples(db, now)
    db.flush()
    _runtime_samples()
    return specs


def _feature(db, users, space, now, *, code, product, module, version, project, request, name,
             rule, background, summary, workflow, checks, question, reply):
    pm, qa = users["pm"], users["qa"]
    library_id = space.legacy_library
    created = now - timedelta(days=20)
    reviewed = now - timedelta(days=17)
    for external, kind, title, assigned in ((code - 100, "UR", request, "pm"), (code, "SR", name, "dev")):
        db.add(UserRequirement(
            library_id=library_id, external=str(external), kind=kind, title=title, product=product,
            project=project, priority=1, status="active", stage="testing", url="",
            description=f"{background}\n{summary}", acceptance=checks, opened_by=pm.username,
            requested_date=(now.date() + timedelta(days=3)).isoformat(),
            opened_date=created.date().isoformat(), last_edited_date=reviewed.date().isoformat(),
            assigned_to=users[assigned].username, imported_at=reviewed,
        ))
    module_id = db.query(Module.id).filter_by(library_id=library_id, name=module).scalar()
    spec = FeatureSpec(library_id=library_id, product=product, module_id=module_id, module_name=module,
                       name=name, version=version, status="verified", summary=summary,
                       current_prd="", updated_by=pm.username, created_at=created, updated_at=reviewed)
    db.add(spec)
    db.flush()
    db.add(PrdFile(feature_id=spec.id, owner_id=pm.id))
    initial = (f"# {name}\n\n{product} · {version} · 研发需求 #{code}\n\n"
               f"## 用户诉求\n\n{background}\n\n## 核心规则\n\n{summary}")
    feature_prd.set_body(db, spec, initial, pm.username, created)
    db.flush()
    db.add(FeaturePrdComment(feature_id=spec.id, user_id=qa.id, actor=qa.username,
                             actor_name=qa.display_name, content=question, created_at=created + timedelta(days=1)))
    final = initial + f"\n\n## 操作流程\n\n{workflow}\n\n## 验收标准\n\n{checks}"
    feature_prd.set_body(db, spec, final, pm.username, reviewed)
    db.add(FeaturePrdComment(feature_id=spec.id, user_id=pm.id, actor=pm.username,
                             actor_name=pm.display_name, content=reply,
                             created_at=reviewed))
    db.add(FeaturePrdLike(feature_id=spec.id, user_id=qa.id, actor_name=qa.display_name,
                          created_at=reviewed + timedelta(hours=1)))
    manual = _manual(db, space, reviewed, product, module, f"{product} · {module}客服手册",
                     f"{summary}\n\n{question}\n{reply}\n\n核对示例\n{checks}")
    manual.linked_stories = [dict(id=str(code), title=name, product=product, status="active")]
    # An individual PRD can be selected for delivery, but the module directory deliberately
    # excludes such files. Give QA a separate current module overview with the same source.
    overview = FeatureSpec(
        library_id=library_id, product=product, module_id=module_id, module_name=module, name=module,
        status="verified", summary=summary, current_prd="", updated_by=qa.username,
        created_at=reviewed, updated_at=reviewed,
    )
    db.add(overview)
    db.flush()
    body = f"# {product} · {module}\n\n{summary}\n\n## 现行流程\n\n{workflow}\n\n## 常见问题\n\n{question}\n\n{reply}"
    feature_prd.set_body(db, overview, body, qa.username, reviewed)
    for item in (spec, overview):
        db.add(FeatureSpecDocument(feature_id=item.id, archive_doc_id=manual.id, added_by=pm.username,
                                   added_at=reviewed, note="用户咨询与回归验收参考"))
    db.add(BusinessRule(
        library_id=library_id, author_id=pm.id, product=product, code=rule,
        project="", module="", version="", environment="", approved=1, deployed=1,
        versions=[RuleVersion(
            number=1, title=name, content=f"{summary}\n{workflow}", source=manual.title,
            owner=pm.display_name, author=pm.username, created_at=reviewed, allow_ai=True, allow_product=True,
            approved_by="admin", approved_at=reviewed + timedelta(days=1),
            deployed_by="admin", deployed_at=reviewed + timedelta(days=2),
            evidence=f"演示 · {product}操作手册核验通过",
        )],
    ))
    return spec


def _manual(db, space, at, product, module, title, text):
    doc = ArchiveDocument(
        library_id=space.legacy_library, source_key=f"demo/{product}/{module}", source_type="manual",
        repo="演示 · 服务手册", doc_type="操作手册", title=title, folder_path=product,
        product=product, module_name=module, module_names=[module], doc_created_at=at, doc_updated_at=at,
        status="verified", body_text=text, excerpt=text[:150], char_count=len(text),
        content_hash=sha256(f"{title}\n{text}".encode()).hexdigest(), reviewed_by="pm", reviewed_at=at, imported_at=at,
    )
    db.add(doc)
    db.flush()
    # Local archive snapshot URL is resolved by the knowledge center without contacting Yuque.
    source = EnterpriseSource(
        library_id=doc.library_id, space_id=space.id, source="yuque", url=f"https://www.yuque.com/archive/doc/{doc.id}",
        folder=doc.repo, product=product, module=module, project="", version="", domain=product,
        knowledge_type=doc.doc_type, allow_ai=True, allow_product=True, status="pending",
    )
    enterprise.promote_text(db, source, title, text, "admin")
    doc.promoted_source_id = source.id
    db.add(KnowledgePolicy(source_id=source.id, revision=source.revision, level="public",
                           allow_cloud=False, allow_original=True, summary=text.splitlines()[0]))
    db.add(ArchivePolicyBinding(archive_id=doc.id, source_id=source.id))
    return doc


def _run(db, at, actor, trace, task, model, incoming, outgoing, elapsed):
    provider = "openai" if model.startswith("gpt-") else "deepseek"
    run_id = uuid4().hex
    db.add(Run(
        id=run_id, created_at=at, actor=actor, agent="product" if task == "answer" else "kasiqa", task=task,
        trace=trace, prompt="演示 · 模拟调用", model=model, status="ok",
        mode="chatgpt" if provider == "openai" else "cloud", elapsed_ms=elapsed,
        input_tokens=incoming, output_tokens=outgoing, citations=[],
        **billing.charge(provider, model, incoming, outgoing, at=at),
    ))
    return run_id


def _activity(db, users, now):
    # Personal shelves require a product or QA role. Delivery-only users keep their own permissions.
    updated = now.replace(tzinfo=None)
    for role, prompts in {
        "admin": ["查研发进度", "近一周发版风险"],
        "pm": ["星港票务锁座多久释放？", "青禾会员消费券部分退款会退券吗？"],
        "qa": ["我的 Bug", "近一周发版风险"],
    }.items():
        owner = users[role].id
        for prompt in prompts:
            db.add(HomeItem(owner=owner, kind="prompt", target="auto", title=prompt,
                            shortcut="prompt:" + prompt.lower(), text=prompt, updated=updated))
        db.add(HomeItem(owner=owner, kind="skill", target="auto", title="查看交付风险",
                        shortcut="skill:查看交付风险", text="近一周发版风险", updated=updated))
        db.add(HomeItem(owner=owner, kind="document", target="prd", title="星港票务 · 选座验收摘要",
                        text="演示文档分析\n锁座有效期为 5 分钟。请分别在第 299 秒和第 300 秒核对余票，"
                             "并复测刷新、断线重连、重复支付回调。", updated=updated))
        if role in ("admin", "pm"):
            question = "青禾会员消费券部分退款会退券吗？"
            db.add(HomeItem(owner=owner, kind="product", target="auto", title=question,
                            text=question, updated=updated))

    # Recent daily and older weekly samples cover the previous period even in the 90-day view.
    # Historical aggregates have no live job or worker ID.
    for days in (*range(1, 15), *range(21, 180, 7)):
        at = now - timedelta(days=days)
        count = (12 if days < 7 else 8) + days % 4
        for key, amount in {"generated": count, "checked": count, "fixed": 1, "reused": 3,
                            "auto_points": count - 1, "pending_points": 1, "assisted": 1}.items():
            db.add(WorkEvent(actor="qa", day=at.date(), kind=f"delegated.{key}", amount=amount))
        db.add(WorkEvent(actor="pm", day=at.date(), kind="model", amount=1))
        _run(db, at, "qa", f"demo-qa-{days}", "generate", "gpt-6.1-terra",
             count * 300, count * 125, count * 211)
        _run(db, at, "pm", f"demo-pm-{days}", "answer", "deepseek-v4-flash", 510 + days * 20, 148, 930)

    pending = SupportTicket(author_id=users["qa"].id, status="processing", content="锁座用例希望补充跨设备操作。",
                            created_at=now, updated_at=now)
    db.add(pending)
    db.flush()
    for job in db.query(GenerationJob):
        story_id = tracing.story_number(job)
        if job.owner == "qa" and story_id == "8601":
            db.add(TicketJob(ticket_id=pending.id, job_id=job.id, story_id=story_id))
        for task, label, model, ms in [("analyze", "需求分析", "gpt-6.1-terra", 1430),
                                       ("generate", "用例生成", "gpt-6.2-sol", 3910)]:
            at = now - timedelta(minutes=2 if task == "analyze" else 1)
            # The timeline joins a trace to usage by ID. Separate IDs would show duplicate calls.
            run_id = _run(db, at, job.owner, job.id, task, model, 3210, ms // 3, ms)
            db.add(TraceEvent(
                id=run_id, created_at=at.replace(tzinfo=None), kind="model", label=label, status="ok", job_id=job.id,
                actor=job.owner, story_id=story_id, elapsed_ms=ms, code_version="demo",
                summary=f"演示 · {label}成功", detail={"model": model, "note": "模拟调用，未产生真实费用"},
            ))
    db.add(SupportTicket(author_id=users["pm"].id, status="resolved", content="需要回看退券规则的历史版本。",
                         reply="已在功能点 PRD 中保留两个版本，可查看修订差异。", handler_id=users["admin"].id,
                         created_at=now - timedelta(days=3), updated_at=now - timedelta(days=2)))
    db.add(Operation(actor="admin", action="处理意见", target="退券规则的历史版本",
                     detail="演示 · 已回复产品同学", created_at=now - timedelta(days=2)))

    def metrics(missed):
        return {key: dict(count=count, total=12, rate=count / 12) for key, count in (
            ("missed", missed), ("p0_missed", 0), ("wrong_reuse", 0))}

    db.add(EvaluationSummary(actor="admin", name="演示 · 选座和退券回归", created_at=now,
                             summary=dict(samples=12, regressed=False, new_count=0, fixed_count=1,
                                          current=metrics(1), baseline=metrics(2))))


def _security_samples(db, now):
    # Use fictional actors that cannot be mistaken for actions of the five demo accounts.
    for hours, role, channel, outcome, reason in (
        (72, "管理", "transfer", "updated", "permission"),
        (52, "测试", "export", "denied", "permission"),
        (32, "产品", "context", "isolated", "injection"),
        (18, "项目", "home", "redirected", "off_topic"),
        (12, "测试", "gateway", "redacted", "input_redacted"),
        (10, "产品", "gateway", "blocked", "cloud_denied"),
    ):
        db.add(SecurityEvent(actor=f"演示模拟-{role}", channel=channel, outcome=outcome,
                             reason=reason, created_at=now - timedelta(hours=hours)))


def _runtime_samples():
    """Only initialize the new, private log directory owned by this disposable instance."""
    from .. import config
    from ..api import runtime_logs

    if config.demo_dir is None or runtime_logs.ROOT != Path(config.demo_dir.name) / "runtime-logs":
        return
    try:
        runtime_logs.ROOT.mkdir(mode=0o700)
    except FileExistsError:
        return

    # A slow browser event and its server request share a searchable example request ID.
    for kind, category, path, rid, status, ms, error in (
        ("browser", "resource", "app.css", "DEMO-ASSET", 0, 0, ""),
        ("browser", "script", "app.js", "DEMO-SCRIPT", 0, 0, "TypeError"),
        ("browser", "network", "/api/jobs", "DEMO-NET", 0, 814, "NetworkError"),
        ("business", "", "演示任务 · 需求分析", "DEMO-TASK", 0, 1290, "示例附件缺少正文"),
        ("http", "", "/api/guide", "DEMO-GUIDE", 200, 128, ""),
        ("browser", "slow", "/api/jobs", "DEMO-SEAT", 200, 3520, ""),
        ("http", "", "/api/jobs", "DEMO-SEAT", 200, 3740, ""),
    ):
        runtime_logs.write(dict(
            actor="演示模拟-测试", mode="演示模拟", ip="", kind=kind, category=category, path=path,
            method="GET" if kind == "http" else "", rid=rid, status=status, ms=ms,
            slow=ms > runtime_logs.SLOW_MS, error=error,
        ))
