"""Reversible change-impact preview. Only a positively identified peripheral
branch can be deferred. No calls to external services or case generation.
"""
import re
from collections import Counter

from . import ticketing_rules

# Match the narrow branch before its broader business domain. A query form is
# not necessarily being changed just because the order query itself is.
_COMMON = (
    ("查询表单", r"查询条件.{0,18}重置|重置.{0,6}查询", r"重置|筛选|查询条件|搜索条件|查询表单"),
    ("位置资料", r"经度|纬度|经纬度|(?:公司|车场)地址|省市区字段", r"地址|经纬|经度|纬度|位置资料|地图|地理|坐标|定位"),
)
_PARKING = (
    ("停车预约", r"(车辆|车位)预[约定订]|预[约定订](车辆|车位)", r"预[约定订]"),
    ("区域维护", r"(新增|创建|修改|删除)区域|区域管理", r"区域管理|区域维护|(?:新增|创建|修改|删除)区域"),
    ("权限组维护", r"(新增|创建|修改|删除)权限组|权限组管理", r"权限组|角色管理"),
    ("车位开关", r"(?:启用|禁用|停用).{0,4}车位", r"车位管理|车位开关|(?:启用|禁用|停用).{0,4}车位"),
    ("储值车资料", r"储值车", r"储值车|储值卡"),
    ("纸券制作", r"创建纸质优惠券", r"纸券|纸质|发券|制券"),
    ("可选记录字段", r"(?:RecordCode|UserPhone).{0,42}非必填|可选字段RecordCode", r"停车记录编码|手机号|RecordCode|UserPhone"),
    ("单独扫码进出", r"扫码进出场", r"扫码|通道码|进出方向|二维码|无牌车"),
    ("人工进出管理", r"入场补录|手动[进出入]场|场内车删除", r"补录|手动|人工进出|场内车删除"),
    ("停车说明排期", r"停车说明.{0,26}(上架|发布日期|排序|生效时间|标签位置)", r"上架|发布日期|排序|排期|生效时间|标签位置"),
)

# A match linking an item to an explicitly identified change always wins over
# peripheral signals in other member rows. Evidence text is never put in the report.
_DOMAINS = (
    ("车位数量", r"车位数量|总车位|剩余车位|占用车位|分区车位|车位数(?!据)|车位同步"),
    ("计费与补缴", r"查费|停车费|超时.{0,8}计费|停车总费|补缴|算费|计费|跳价|停车时长"),
    ("车牌限制", r"车牌.{0,8}(?:绑定|保存|上限|数量|修改)|绑定车牌|车牌限制"),
    ("积分兑换", r"积分(?:兑换|抵扣|抵现|兑时长|优惠)|兑换比例"),
    ("优惠配置", r"优惠券|多券|优惠共享|会员折扣|可用优惠|优惠类型|促销活动"),
    ("停车说明", r"停车(?:缴费)?说明"),
    ("待支付订单取消", r"待支付.{0,12}取消|取消.{0,8}待支付"),
    ("停车缴费", r"停车缴费|车牌缴费|缴费|停车支付"),
    ("退款", r"退款|退票|退费"), ("开票", r"发票|开票"),
    ("会员卡", r"会员卡|储值卡|权益卡|次卡"), ("核销", r"核销|验票"),
    ("访问控制", r"授权|登录|鉴权|权限验证"), ("订单支付", r"订单支付|支付回调|支付通知"),
)
# Links strong enough to retain even when they occur inside a peripheral item.
_DEPENDENCIES = (
    ("安全和访问控制", r"签名|验签|鉴权|权限不足|未授权|越权|隔离|拒绝访问|泄露|AccessCode|HTTPS|敏感数据"),
    ("支付与资金", r"金额|待付|实付|已付|扣款|退款|核销|回调|通知入账|支付|结算|交易方式|计费|停车费|补缴|缴费|算费|优惠上限|只免当天|重复减免"),
    ("通行与车位状态", r"放行|开闸|锁车|进出方向|车位数据|车位释放|车位占用|车位数量|总车位|剩余车位|占用车位|分区车位|车场编号|车场编码|停车场编号"),
    ("并发与恢复", r"回滚|重复提交|并发|幂等|恢复数据|状态流转|跨租户"),
    *ticketing_rules.DEPENDENCIES,
)
_OCR = re.compile(r"\[正文图片\d+\s*识别文字\]")
_TASK = re.compile(r"禅道任务\s*#(\d+)")
_SPAN = re.compile(r"字符\s*(\d+)[–-](\d+)")


def _evidence(state):
    confirmed = state.get("confirmed") or {}
    scopes = [s for s in confirmed.get("selected_scopes", []) if s and s not in (confirmed.get("ignored_scopes") or [])]
    inputs = [*scopes, str(confirmed.get("custom_note") or "")]
    inputs.extend(str(a.get("answer") or "") for a in confirmed.get("answers") or [] if isinstance(a, dict))
    attachments = {key: (kind, body or "") for key, kind, body in state.get("_impact_sources", [])}
    offsets, incomplete = {}, False
    for card in (c for m in state.get("messages", []) for c in m.get("cards", []) if c.get("type") == "zentao_story"):
        # Only a task selected for this job with a successful read can supply context.
        checked = {str(k) for k in card.get("_taskChecked") or []}
        for source in card.get("taskSources") or []:
            if source.get("source_type") != "zentao_task":
                continue
            task = _TASK.search(str(source.get("title", "")))
            if not task or task[1] not in checked or source.get("status") != "ok":
                continue
            kind, text = attachments.get(source.get("attachment_id"), ("", ""))
            if kind != "zentao_task" or not text:
                continue
            # OCR often shows existing screens, example venues and other products.
            # Only the authored part may establish that those branches changed.
            core = _OCR.split(text, 1)[0]
            description = core.split("## 任务描述", 1)[-1].strip()
            if description in ("", "(空)", "（空）", "暂无描述"):
                continue
            offsets[task[1]] = len(core)
            inputs.append(core)
        incomplete |= not checked.issubset(offsets)
    stories = [text for kind, text in attachments.values() if kind == "zentao_story" and text]
    inputs.extend(_OCR.split(t, 1)[0] for t in stories)
    scope = "\n".join(scopes)
    context = "\n".join(inputs)
    parking = bool(re.search(r"停车|车场|车牌|车位", scope))
    ticketing = any(ticketing_rules.in_scope(s) for s in scopes)
    domains = _DOMAINS + (ticketing_rules.DOMAINS if ticketing else ())
    direct = [(label, pat) for label, pat in domains if re.search(pat, context)]
    branches = _COMMON + (_PARKING if parking else ()) + (ticketing_rules.BRANCHES if ticketing else ())
    specific = scope.strip() and (direct or any(re.search(pat, scope) for _, _, pat in branches))
    protect = incomplete or not specific or re.search(r"全量回归|全量测试|所有接口|全部接口|所有功能|全功能|不裁剪", context)
    links = [(label, pattern, bool(re.search(explicit, context, re.I))) for label, pattern, explicit in branches]
    return dict(links=links, direct=direct, protect=bool(protect), offsets=offsets,
                summary=f"本地比对 {len(scopes)} 个确认范围、{len(stories)} 份需求和 {len(offsets)} 份任务正文，未比对代码。"
                        + ("范围较宽或证据不足，保留原标准。" if protect else "暂缓项仍在完整测试中。"))


def _point(row, evidence):
    source = row.get("source") or ""
    # 暂缓须有测试点本身的明确依据。结构化字段只能用来保护相关结果。
    text = "\n".join(row.get(k) or "" for k in ("point", "business_object", "operation", "expected",
                                              "precondition", "clarification"))
    if source in ("确认范围", "确认卡", "补充要求") or source.startswith(("禅道需求", "确认卡 ·", "补充要求 ·")):
        return "直接影响", "来自本次需求或已确认的业务要求"
    task = _TASK.search(source)
    if task:
        offset = evidence["offsets"].get(task[1])
        span = _SPAN.search(source)
        if offset is None or not span:
            return "谨慎保留", "无法核对该任务中的原始位置"
        if int(span[1]) <= offset:
            return "直接影响", f"关联已读取的任务 #{task[1]} 正文"
    matched = [(name, linked) for name, pattern, linked in evidence["links"] if re.search(pattern, row["point"], re.I)]
    for name, linked in matched:
        if linked:
            return "直接影响", f"变更材料提及{name}"
    # Listing an adjacent feature in an interface manual is not sufficient to
    # establish its use. Protect transactional outcomes before considering deferral.
    dependency = next((name for name, pat in _DEPENDENCIES if re.search(pat, text, re.I)), None)
    # 去掉明确的展示用语后仍有交易依据时，不能因包含外围词就推迟整个场景。
    subject = text
    for name, pattern, _ in ticketing_rules.BRANCHES:
        if (name, False) in matched:
            subject = re.sub(pattern, "", subject)
    for name, pat in evidence["direct"]:
        # A publishing calendar is a separate concern from the notice content.
        if name == "停车说明" and ("停车说明排期", False) in matched:
            continue
        if re.search(pat, subject):
            return "直接影响", f"与变更材料中的{name}相关"
    if matched and not dependency:
        return "暂缓", f"需求和确认范围未指向{matched[0][0]}，建议在完整测试复核"
    if dependency:
        return "关联回归", f"需核对{dependency}是否受变更影响"
    return "谨慎保留", "没有足够依据将此项移出标准范围"


def _classify(group, rows, minimum, evidence, titles):
    if minimum == "full":
        return "完整测试", "原标准范围未纳入，保留在完整测试"
    if minimum == "smoke" or group["priority"] == "P0":
        return "核心保障", "保留冒烟范围" if minimum == "smoke" else "保留 P0 风险项"
    if any(p["refinement"].get("manual") or p["refinement"].get("necessity") in ("人工保留", "必测") for p in rows):
        return "核心保障", "保留人工指定或标记为必测的检查项"
    if evidence["protect"]:
        return "谨慎保留", "未确定具体变更、资料不完整或要求全面回归"
    if any(p.get("dimension") in ("并发", "并发与幂等", "回归影响", "权限") for p in rows):
        return "关联回归", "涉及并发、权限或原有功能的回归风险"
    checks = [_point(p, evidence) for p in rows]
    # Never remove a flow by its title or by the first check alone.
    for category in ("直接影响", "关联回归", "谨慎保留"):
        for kind, reason in checks:
            if kind == category:
                return kind, reason
    for title in titles:
        kind, reason = _point({"point": title}, evidence)
        if kind in ("直接影响", "关联回归"):
            return kind, reason + "，保留流程全部步骤"
    # 仅在整组将被暂缓时保护票务风险。沿用流程审核的结论，避免以外围关键词覆盖异常和边界。
    if group.get("kind") in ("异常", "边界") and any(ticketing_rules.inspect(p) for p in rows):
        return "关联回归", f"保留票务{group['kind']}检查"
    return checks[0]


def assess(groups, scenes, items, risk, state):
    evidence = _evidence(state)
    by_scene = {s["id"]: s for s in scenes}
    by_point = {r["id"]: r for r in items if not r.get("exclusion")}
    counts = Counter()
    ratings = {}
    for group in groups:
        members = [by_scene[sid] for sid in group["scene_ids"]]
        rows = [by_point[p] for s in members for p in s["point_ids"]]
        titles = [group["title"], *(s["title"] for s in members)]
        minimum = risk["ratings"][group["id"]]["minimum"]
        category, reason = _classify(group, rows, minimum, evidence, titles)
        included = category not in ("暂缓", "完整测试")
        ratings[group["id"]] = dict(included=included, category=category, reason=reason)
        if included:
            counts["total"] += 1
            counts["point_count"] += len(rows)
            if group["decision"] == "保留":
                counts["ready"] += 1
                counts["ready_points"] += len(rows)
    baseline = risk["strategies"]["standard"]["total"]
    return dict(baseline=baseline, total=counts["total"], ready=counts["ready"],
                pending=counts["total"] - counts["ready"], deferred=baseline - counts["total"],
                point_count=counts["point_count"], ready_points=counts["ready_points"],
                summary=evidence["summary"], ratings=ratings)
