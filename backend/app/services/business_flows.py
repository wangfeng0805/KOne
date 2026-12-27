"""Build reversible review flows from saved business scenarios.

Order comes from a short list of known lifecycle transitions, never source
order or fuzzy similarity. Unknown steps and alternate outcomes stand alone.
"""
from collections import defaultdict
import re

from . import ticketing_rules


# Only step labels backed by a matching scenario are shown in the flow title.
# Each recipe describes a distinct execution path. Match more specific ones first.
_ROUTES = {
    "按车票查费": (
        ("车票查费", r"按车票查费.*(?:停车总费用|应缴金额)"),
        ("核算金额", r"停车总费用.*待支付金额与.*计费规则一致"),
    ),
    "车道码缴费": (
        ("获取停车信息", r"车道码.*获取停车信息"),
        ("支付", r"车道码支付"),
    ),
    "车牌缴费": (
        ("识别车牌", r"识别图片上报.*车牌识别.*算费|车牌识别成功"),
        ("查询车辆", r"^(?:验证)?(?:车牌查询|按车牌查询停车记录)$|车牌查费请求中的车牌|按车牌号.*查询/缴费.*车辆记录|车牌在场查询|ParkingID与车辆实际所在车场一致"),
        ("关联停车记录", r"RecordCode与停车记录编码一致.*查费.*缴费.*出场关联"),
        ("核对收费规则", r"车场临停收费规则列表及详情.*车牌查费计费依据"),
        ("核对计费时间", r"^查费时核对停车记录和计费时段|入场时间EntranceDate.*用于计费时长"),
        ("核算费用", r"^(?:验证)?(?:停车费查询|按车牌查费|查询停车费)$|按车牌查费返回停车总费用|核对分段停车费用与合计|^车牌(?:查费|算费)成功"),
        ("优惠抵扣", r"^(?:停车费)?(?:优惠抵扣|优惠券抵扣)$"),
        ("提交缴费", r"提交缴费并核对交易标识|缴费金额Amount.*参与计费|^提交停车缴费"),
        ("确认支付", r"缴费成功时返回|实付金额PayAmount与应付金额一致时缴费成功|^(?:停车缴费|支付)成功$"),
        ("核对缴费通知", r"接收缴费通知并核对交易信息|缴费通知接口.*(?:更新|完成缴费通知)|^(?:停车场)?缴费通知(?:成功)?$"),
        ("确认待付归零", r"待支付金额.*缴费完成后归零"),
        ("核验出场", r"^车辆(?:出场|离场)$|缴费成功后车辆出场|标准功能.*车牌查费.缴费.出场|按标准功能.*车牌查费.缴费.出场"),
        ("订单对账", r"交易订单记录.*查费.*缴费.*出场.*订单一致|查询交易订单核对出场记录"),
    ),
    "停车用券": (
        ("发放电子券", r"向入场车辆分配电子优惠券"),
        ("查费选券", r"核对查费返回的优惠券清单"),
        ("核对应缴", r"应用优惠券后核对应缴金额"),
        ("核销对账", r"CouponCode.*核销.*缴费记录"),
    ),
    "待支付订单取消": (
        ("查看取消入口", r"按(?:后台)?配置展示.*待支付订单取消按钮|待支付订单增加取消按钮$"),
        ("取消订单", r"待支付订单页面存在取消按钮.*取消操作"),
        ("核对取消结果", r"取消待支付订单后的状态|待支付订单点击取消按钮后的订单状态"),
    ),
    "车辆打折": (
        ("执行打折", r"对车辆执行打折"),
        ("取消打折", r"取消已存在的车辆打折记录"),
    ),
    "车辆预约": (
        ("预约车辆", r"(?<!取消)车辆预约(?:接口|成功)"),
        ("取消预约", r"取消车辆预约"),
    ),
    "车位预约": (
        ("预约车位", r"车位预约成功|可成功预约车位"),
        ("取消预定", r"取消车位预约|取消已预约车位"),
    ),
    "分区车位同步": (
        ("查询车场总量", r"核对车场总车位、剩余与占用数量|车场总的?车位数量、剩余车位数量、占用车位数量"),
        ("查询分区", r"查询分区列表|分区列表查询"),
        ("读取分区明细", r"查询分区名称与可用车位明细"),
        ("分区落库", r"同步并落库各分区的车位数|不同区域.*车位数量.*(?:落库|记录[在到]数据库)"),
        ("汇总核对", r"核对分区与车场汇总车位数"),
    ),
    "实时车位核对": (
        ("查询车位状态", r"查询车位状态接口"),
        ("核对占用明细", r"查询车位占用明细接口"),
        ("校验实时总量", r"查询实时车位信息接口.*占用明细一致"),
    ),
    "车位数据同步": (
        ("保存车场信息", r"车场信息落库时.*字段与接口返回一致"),
        ("车位数量落库", r"同步并落库车场车位数"),
        ("核对内外数据", r"对外总车位数.*对内总车位数.*数据一致性"),
    ),
    "停车说明": (
        ("创建", r"创建停车说明配置"),
        ("配置内容和位置", r"配置停车说明的内容与位置|停车说明的展示位置.*配置项可保存"),
        ("编辑正文", r"编辑停车说明正文"),
        ("启用发布", r"保存并启用停车说明发布设置"),
        ("核对上架顺序", r"停车说明按上架时间与排序配置控制展示"),
        ("核对渠道", r"按发布渠道展示停车说明|同一停车说明在多个发布对象渠道"),
        ("核对车场展示", r"按车场展示缴费说明|不同车场停车缴费说明展示"),
    ),
    "车场管理": (
        ("保存车场资料", r"车场基本信息保存与展示"),
        ("保存坐标", r"停车场经度、纬度可输入并保存|保存并核对车场经纬度"),
        ("核对启用状态", r"车场启用状态与可用性"),
    ),
    "停车功能": (
        ("启用后台功能", r"后台功能按配置启用对应功能"),
        ("核对小程序", r"小程序使用停车标准功能页面.*与后台配置一致|小程序停车页面按后台配置展示"),
    ),
    "停车优惠": (
        ("配置优惠类型", r"会员折扣.*积分抵扣.*勾选与保存|保存车场可用优惠及共享设置"),
        ("核对车场共享设置", r"不同车场按配置可使用不同优惠类型及优惠共享"),
        ("展示会员折扣", r"按配置展示会员折扣优惠类型"),
        ("核对折扣适用性", r"不同车场可用优惠类型中会员折扣的展示与使用"),
        ("缴费使用折扣", r"会员折扣优惠类型在停车缴费中可用"),
    ),
    "会员积分兑时长": (
        ("核对会员资格", r"仅.+会员可使用积分兑换停车时长"),
        ("确认绑牌", r"积分兑换停车时长前需完成车牌绑定校验"),
        ("兑换时长", r"已绑定车牌时的优惠资格|已提前绑定车牌.*兑换停车时长"),
        ("抵扣停车费", r"提前绑定车牌后按积分规则抵扣停车费用"),
    ),
    "积分抵现": (
        ("进入规则管理", r"查看积分规则和管理入口"),
        ("配置全局规则", r"全局停车积分抵现规则.*配置|配置全局停车积分抵现规则"),
        ("启用规则", r"^积分抵现规则启停与生效|积分抵现规则有效状态可展示并生效"),
        ("核算车场抵扣", r"^按车场兑换比例计算积分抵扣$"),
    ),
    "计费模式": (
        ("核对配置", r"车场计费模式字段.*配置一致"),
        ("查费缴费", r"车牌查费/缴费按对应计费模式执行"),
    ),
    "车辆状态": (
        ("传入车牌", r"车牌号字段的传递与识别.*传入车牌号"),
        ("核对状态变化", r"车辆状态字段.*查费.*缴费.*出场.*状态变化"),
    ),
    "用券规则": (
        ("核对适用渠道", r"校验优惠券适用渠道"),
        ("核对自动用券", r"核对优惠券自动使用规则"),
        ("核算优惠", r"自动使用优惠券后应缴费用与停车费.*计算关系一致"),
    ),
    "交易订单查询": (
        ("查询总记录数", r"TotalCount与查询条件下的实际总记录数一致"),
        ("比对订单列表", r"订单列表接口返回的TotalCount与List实际条数一致"),
        ("核对订单唯一性", r"列表返回多条订单时.*OrderID唯一"),
    ),
    "车辆信息": (
        ("读取车牌", r"客户信息接口返回的车牌号码.*正确读取"),
        ("查询车辆", r"以有效车牌号发起.*返回对应车辆信息"),
        ("核对车辆资料", r"CustomerVehicleInfoDto.*车辆信息可正确获取"),
    ),
}
_ROUTES = tuple((name, tuple((label, re.compile(pattern, re.I)) for label, pattern in stages))
                for name, stages in _ROUTES.items())

# A mixed positive/negative scenario is indivisible at this layer. Preserve
# every boundary and error flagged by the previous review, even in a subcheck.
_FAILURE = re.compile(
    r"异常|失败|错误|缺失|不匹配|不相等|无效|非法|过期|越权|权限不足|拒绝|拦截|报错|禁止|"
    r"幂等|并发|重复(?:请求|支付|扣费|缴费|回调|通知|优免)|多[个]?账号.*(?:支付|提示)|"
    r"同时(?:唤起)?支付|未绑定|无牌车|未传|无在场记录|找不到|不可(?:用|使用)|未配置|"
    r"不被接受|正反校验|锁车状态|未授权|丢失|余位不足|不允许|重试|冲突|撤销失败|超时重试|网络超时|断网|回滚"
)
_BOUNDARY = re.compile(
    r"边界|临界|上限|下限|阈值|缺省|省略可选|少于|小于|大于|不超过|最[大小]支付|(?:金额|费|余位|数量)为0(?![0-9.])|超(?:时|长|过|出)|未准时|宽限期|恰好|刚好|"
    r"最大值|最小值|有效期|为空|为零时|[0-9]+(?:分钟|小时|天)(?:内|外|后)|零元|(?<!\d)0元"
)
_CHANNEL = re.compile(r"微信支付|支付宝|扫码枪|无感支付|现金支付|建行|工行|农行|银联|零钱机")
_BRANCH = re.compile(r"非临时车|临时车|储值车|月租车|固定车|新能源车|\d+(?:\.\d+)?(?:分钟|小时|元|%)")
_LOCATION = re.compile(r"[\u4e00-\u9fa5A-Za-z0-9]+?大剧院")
_VENUE = re.compile(r"([\u4e00-\u9fa5A-Za-z0-9]+?大剧院).*?积分抵[现扣]")
_LIFECYCLE = re.compile(r"^(?:验证)?(新增|创建|修改|编辑|删除)([\u4e00-\u9fa5A-Za-z0-9]{1,16}?)接口")


def _risk(group, points):
    dims = " ".join(p.get("dimension") or "" for p in points)
    if re.search("异常|并发|幂等", dims):
        return "异常"
    if "边界" in dims:
        return "边界"
    # Keep assertions of a successful reconciliation separate from error branches.
    text = "\n".join([group["title"]] + [p["point"] for p in points])
    text = re.sub(r"避免(?:对接改造后)?订单记录缺失或错乱|不报错|不导致解析失败", "", text)
    if _FAILURE.search(text):
        return "异常"
    if _BOUNDARY.search(text):
        return "边界"
    return ""


def _step(title):
    title = re.sub(r"\s+", "", title)
    match = _LIFECYCLE.search(title)
    if match:
        action, obj = match.groups()
        label = {"新增": "创建", "编辑": "修改"}.get(action, action)
        return obj + "管理", ("创建", "修改", "删除").index(label), label
    match = _VENUE.search(title.removeprefix("验证"))
    if match:
        name = match[1] + "积分抵扣"
        if re.search("规则启停|状态为有效", title):
            return name, 0, "启用规则"
        if re.search("适用范围|限定停车场地", title):
            return name, 1, "核对适用车场"
    for route, stages in _ROUTES:
        for index, (label, rx) in enumerate(stages):
            if rx.search(title):
                return route, index, label
    return None


def _scope(points):
    """Do not join differing documents, actions, prerequisites or overrides."""
    if any((p.get("refinement") or {}).get("manual") or p.get("split_from") for p in points):
        return None
    scopes = set()
    for p in points:
        source = (p.get("source") or "").split(" · ", 1)[0].strip()
        # Parallel tasks of the same requirement share a functional description.
        if re.fullmatch(r"禅道(?:任务|需求) #\d+.*|确认范围", source):
            source = ""
        scopes.add((source, p.get("action"), bool(p.get("selected")),
                    (p.get("precondition") or "").strip(), (p.get("clarification") or "").strip()))
    return scopes.pop() if len(scopes) == 1 else None


def _chains(groups, by_point, kinds):
    buckets = defaultdict(lambda: defaultdict(list))
    venues = {}
    for g in groups:
        points = [by_point[k] for k in g["point_ids"]]
        # 旧版已保存的场景也逐点核对。不能仅凭场景标题拼接步骤或掩盖反向预期。
        tickets = [ticketing_rules.inspect(p) for p in points]
        risks = {t.risk for t in tickets if t}
        kind = _risk(g, points)
        if "异常" in risks:
            kind = "异常"
        elif not kind and "边界" in risks:
            kind = "边界"
        if kind:
            kinds[g["id"]] = kind
            continue
        ticket_variants = ()
        if any(tickets):
            stages = {(t.stage, t.variants) for t in tickets if t}
            if not all(tickets) or len(stages) != 1:
                continue
            stage, ticket_variants = stages.pop()
        else:
            stage = _step(g["title"])
        scope = _scope(points)
        if not stage or scope is None:
            continue
        route, index, label = stage
        source, *state = scope
        text = "\n".join([g["title"]] + [p["point"] for p in points])
        if route == "车牌缴费" and ("车票" in text or "车道码" in text):
            continue
        variants = tuple(sorted(set(_CHANNEL.findall(text))))
        if len(variants) > 1:
            continue
        branches = tuple(sorted(set(_BRANCH.findall(text))))
        venues[g["id"]] = {re.split(r"验证|展示|限定在|限定为|停车场地为|名为|仅在", site)[-1]
                           for site in _LOCATION.findall(text)}
        key = (g["system"], g["decision"], route, variants, branches, ticket_variants, *state)
        buckets[key][source].append((index, label, g))

    for (_, _, route, *_), documents in buckets.items():
        # A single compatible interface can inherit the task's exit milestone.
        # Never combine two different specifications or pick between alternatives.
        if route == "车牌缴费" and "" in documents:
            overview = documents[""]
            providers = [steps for name, steps in documents.items()
                         if name and any(label == "核对缴费通知" for _, label, _ in steps)]
            if (len(overview) == 1 and overview[0][1] == "核验出场" and len(providers) == 1
                    and all(label != "核验出场" for _, label, _ in providers[0])):
                providers[0].extend(documents.pop(""))
        for steps in documents.values():
            locations = set().union(*(venues[g["id"]] for _, _, g in steps))
            if len(locations) > 1:
                continue
            # Repeated matches to one stage do not establish execution order.
            counts = defaultdict(int)
            for index, _, _ in steps:
                counts[index] += 1
            ordered = sorted(step for step in steps if counts[step[0]] == 1)
            if route == "车牌缴费" and not any(
                re.search("车牌|停车|车场|车辆|缴费|算费|ParkingID", g["title"]) for _, _, g in ordered
            ):
                continue
            if len(ordered) > 1:
                title = route + " · " + " → ".join(label for _, label, _ in ordered)
                yield title, [step[2] for step in ordered]


def aggregate(groups, items):
    """Return an ordered, lossless index. Original reviews remain the source of truth."""
    kinds = {}
    chains = {}
    for title, members in _chains(groups, {p["id"]: p for p in items}, kinds):
        for g in members:
            chains[g["id"]] = (title, members)
    results = []
    seen = set()
    for group in groups:
        sid = group["id"]
        if sid in seen:
            continue
        title, members = chains.get(sid, (group["title"], [group]))
        ids = [g["id"] for g in members]
        seen.update(ids)
        kind = "业务流程" if len(ids) > 1 else kinds.get(sid, "独立场景")
        results.append(dict(id=f"F{len(results)+1:03}", title=title, system=group["system"],
                            decision=group["decision"], priority=min(g["priority"] for g in members),
                            kind=kind, scene_ids=ids))
    ready = sum(f["decision"] == "保留" for f in results)
    grouped = sum(f["kind"] == "业务流程" for f in results)
    return dict(original=len(groups), total=len(results), ready=ready, pending=len(results) - ready,
                grouped=grouped, singles=len(results) - grouped, protected=len(kinds), groups=results)
