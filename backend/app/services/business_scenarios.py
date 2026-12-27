"""Business-level review of a refined matrix. A scene is an ordered index of checks.

Only combine checks that share an operation and a compatible outcome. Unrecognised
operations remain singletons. Never rewrite a point, its evidence or its selection.
"""
import re
import unicodedata
from collections import defaultdict

from . import ticketing_rules


def _text(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value or "")).lower()


def _source(row):
    parts = (row.get("source") or "").split(" · ")
    if len(parts) > 1 and parts[1].startswith("字符 ") and not parts[0].startswith(("禅道任务", "禅道需求")):
        return parts[0], parts[1]
    return "", ""


def _first(text, rules):
    return next((name for pattern, name in rules if re.search(pattern, text)), "")


# A document window may be the only link between terse request-field checks.
# Use an endpoint marker to name that window but never join unknown endpoints by field name.
_ENDPOINTS = (
    (r"paytempamount|缴费通知|支付通知|onlineorderid|缴费请求中signtype", "缴费通知"),
    (r"caltempamount|算费接口|算费车牌", "车牌算费"),
    (r"getiorec|查询在场记录|查询车牌在场", "车牌在场查询"),
    (r"scaninout|进出方向|无牌车进场", "扫码进出场"),
    (r"getgatewaitplate|按通道码获取在岗", "查询通道待行车辆"),
    (r"deratemake|商家打折请求", "车辆打折"),
    (r"deratecancel|取消车辆打折|取消优惠时carderateid", "取消车辆打折"),
    (r"ordergetlist|获取交易订单|订单列表|orderbegintime|ordertype|订单金额字段为decimal", "交易订单查询"),
    (r"lotgetlist|获取车位数|isareadetail|车场列表接口", "车位查询"),
    (r"缴费接口传入|缴费请求|缴费失败时|缴费成功时", "提交缴费"),
    (r"停车记录中|生成停车记录", "停车记录"),
    (r"车场地址|经度字段|纬度字段", "车场资料"),
    (r"修改优惠券使用状态", "更新用券状态"),
    (r"纸质优惠券验证|coupondata", "验证纸质券"),
    (r"车牌查费|停车费|查费|算费", "停车查费"),
    (r"卡号|cardno", "停车卡查询"),
)


def _window_names(rows):
    blocks = defaultdict(list)
    for row in rows:
        doc, span = _source(row)
        if doc:
            blocks[doc, span].append(_text(row["point"]))
    return {key: _first(" ".join(values), _ENDPOINTS) for key, values in blocks.items()}


def _parking_rules(t):
    """One administration or customer journey per group, preserving alternative setups."""
    def has(pattern):
        return re.search(pattern, t)

    if has("缴费说明|停车说明|发布对象|标签位置|标签内容|发布设置|发布日期"):
        return _first(t, (
            ("超级管理员|权限|创建人", "停车说明发布权限与记录"),
            ("编辑器|工具|插入|表格|编辑内容", "编辑停车说明正文"),
            ("发布设置|保存发布|发布配置", "保存并启用停车说明发布设置"),
            ("发布对象|小程序.*h5|渠道", "按发布渠道展示停车说明"),
            ("日期|时间|上架|下架|排序", "停车说明生效时间与顺序"),
            ("标签|展示位置|图文|外链|备注|排版", "配置停车说明的内容与位置"),
        )) or "按车场展示缴费说明"
    if has("取消") and has("待支付|订单"):
        return "取消待支付订单后的状态" if has("取消后|状态|取消结果") else "待支付订单的取消入口与操作"
    if has("多[个]?账号|同[一时个].{0,8}(车牌|唤起).{0,12}支付|sso"):
        if has("关闭|未开启|禁止|不允许"):
            return "同车牌多账号支付限制与提示"
        if has("配置项|新增|编辑|保存"):
            return "配置同车牌多账号支付校验"
        return "同车牌多账号发起支付与小程序提示"
    if has("车牌上限|月修改|月内修改|首月|绑定人数|车牌保存限制|车牌数量上限"):
        if has("达到|超过|超出|触发|超限"):
            return _first(t, (("首月", "首月添加车牌数量限制"), ("修改", "车牌月修改次数限制"),
                              ("绑定人数", "同车牌绑定人数限制"))) or "用户车牌保存数量限制"
        return "保存并核对车牌绑定与修改限制"
    if has("提前绑定|未绑定车牌|绑定车牌.*积分|积分兑换.*(绑牌|车牌绑定)"):
        return "未绑定车牌时的优惠资格" if has("未|没有|无法") else "已绑定车牌时的优惠资格"
    if has("同享|共享|叠加使用|优惠类型.*(配置|支持)|会员折扣.*优惠券.*积分"):
        if has("保存|回显|勾选|设置"):
            return "保存车场可用优惠及共享设置"
        return "按车场核对优惠可用范围及叠加规则"
    if has("积分|票面价格|会员等级|限定停车场地"):
        site = _first(t, (("开元", "开元大剧院"), ("陕西", "陕西大剧院")))
        if site:
            return site + ("的积分抵扣规则启停" if has("状态|启用|停用") else "的积分抵扣适用范围")
        if has("状态|失效|启用|停用"):
            return "积分抵现规则启停与生效"
        if has("限定|仅.*会员|会员可使用") and has("兑换停车时长"):
            return "核对积分兑换停车时长的会员资格"
        if has("兑换停车时长|半小时"):
            return "按时长核对积分兑换"
        if has("入口|进入|列表|管理页面|查询"):
            return "查看积分规则和管理入口"
        if has("会员等级|l1|l2|l3") and not has("全局"):
            return "校验积分兑换适用会员等级"
        if has("全局"):
            return "全局停车积分抵现规则配置"
        if has("票面价格|票价"):
            return "积分抵现票价门槛"
        if has("最低|最高|上限|下限|最小|最大|不足"):
            return "单笔订单的积分抵扣上下限"
        if has("积分"):
            return "按车场兑换比例计算积分抵扣"
    if has("小程序.*标准功能|停车标准功能页面"):
        return "小程序停车页面按后台配置展示"
    if has("经度|纬度|坐标"):
        return "车场坐标必填校验" if has("为空|未填|不填|缺失") else "保存并核对车场经纬度"
    if has("停车场(名字|名称|编号|地址|状态)|地下停车场.*(展示|记录)|车场地址") and not has("入参|接口传入|查费返回"):
        return "车场启用状态与可用性" if has("车场状态") else "车场基本信息保存与展示"
    if has("停车时长|停车超过|小时.*计费|分钟.*免费|分钟.*离场|分钟.*出场|跳价|停车.*小时.*元"):
        if has("离场|出场|缴费后"):
            return "缴费后离场宽限期与超时补费"
        return "按停车时长计算分段费用"
    return ""


def _spaces(t):
    if re.search("分区|区域.{0,6}车位|partition|isareadetail", t):
        if re.search("无分区|没有分区|空列表|为空|返回空|无数据", t):
            return "没有分区数据时处理空明细"
        flags = set(re.findall(r"isareadetail.{0,6}?([01])", t))
        if flags == {"0"} and not re.search("为1|传1", t):
            return "关闭分区明细时不返回区域数据"
        if len(flags) == 2 or re.search("为1.*为0|传1.*传0", t):
            return "切换分区明细开关"
        if re.search("落库|入库|保存|数据库", t):
            return "同步并落库各分区的车位数"
        if re.search("合计|之和|汇总", t):
            return "核对分区与车场汇总车位数"
        return "查询分区名称与可用车位明细"
    if re.search("车位数统计方式|remainparkinglottype|统计口径", t):
        return "按配置统计可用车位"
    if re.search("车位|parkingnumber|parkingtotal|parkinglot", t) and not re.search("车位锁|vip|引导|集团|停车位编码|车位状态", t):
        if re.search("落库|入库|数据库|持久化", t):
            return "同步并落库车场车位数"
        if re.search("总车位|空余|剩余|占用|车位总|对内|对外|已用|parkingnumber|parkingtotal", t):
            return "核对车场总车位、剩余与占用数量"
    return ""


def _coupon(t):
    if re.search("创建纸质|生成纸质", t):
        return "创建纸质优惠券"
    if re.search("修改优惠券使用状态|更新优惠券使用状态", t):
        return "更新优惠券的使用状态"
    if re.search("电子券.*分配|分配.*电子", t):
        return "向入场车辆分配电子优惠券"
    if re.search("纸质优惠券验证|验证纸质优惠券", t):
        return "验证纸质优惠券"
    return _first(t, (
        ("maxtime|maxprice|每辆车.{0,8}(优惠最大|最大优惠)|优惠.{0,5}上限", "校验单车优惠金额与时长上限"),
        ("ismorecoupon|多张优惠券", "校验多券叠加开关"),
        ("endtime|过期|截止|截至|有效期|到期|isnow", "校验优惠券有效期"),
        ("isauto|自动使用|默认使用", "核对优惠券自动使用规则"),
        ("usestatus|线上|线下", "校验优惠券适用渠道"),
        ("favorabletype|couponvalue|coupontype|全免|优惠券类型|优惠类型", "按券类型计算减免金额和时长"),
        ("优惠券列表|couponlist|优惠券名称|商户名称|优惠券描述", "核对可用优惠券清单"),
    ))


def _money(t, endpoint):
    if re.search("订单列表|交易订单|订单金额字段为decimal|订单数据|订单记录", t) or endpoint == "交易订单查询":
        return "核对交易订单金额及优惠明细"
    if re.search("缴费接口传入|缴费请求|缴费通知|支付通知|缴费amount|缴费时传入|实缴金额|抵扣金额deduction", t):
        return "提交缴费时核对应缴、实缴和抵扣金额"
    if re.search("出场返回|出场接口", t):
        return "核对出场时的停车费与优惠明细"
    if re.search("优惠券.*(减去|扣减|抵扣后)|减去.*优惠券|应缴费用.*优惠|actualamount.*优惠", t):
        return "应用优惠券后核对应缴金额"
    if re.search("查费.*金额字段|已支付|待支付|优惠金额|总金额|订单总额|总费用|应缴|应付|已缴费金额|需缴费|停车费|实付|actualamount|parkingfee", t):
        return "查费时核对总额、优惠、已付和待付金额"
    return ""


def _document(t, endpoint):
    """Return a scene name and whether the source slice must agree as well."""
    def has(pattern):
        return re.search(pattern, t)

    if has("重复(缴费|支付|提交|通知|收款|扣款)|幂等|同一编号"):
        return "重复缴费通知与幂等校验", False
    if has("跨天|跨月|跨日"):
        return "跨日或跨月时核对计费时段", False
    if has("手动入场|手动出场|出场补录|入场补录|lockstatus|锁车状态|生成停车记录后"):
        return "", True
    if has("无牌车.*费用为0"):
        return "无牌车零费用自动放行", False
    if has("入场免费|freetime.*入场|入场.*免费时长") and not has("超时"):
        return "核对入场免费时长与起计时间", False
    if has("分段费用|分组费用|多段算费"):
        return "核对分段停车费用与合计", False
    if has("无需缴费|无需支付|免缴"):
        return "无需缴费时的提示与放行", False
    if has("超时|timeoutusecoupon|overtime|超出免费|超出离场"):
        if has("优惠券|用券|timeoutusecoupon"):
            return "缴费超时后重新核对用券资格", False
        if has("免费时长|overtime|宽限"):
            return "核对超时免费时长", False
        return "缴费后超时再次查费与补缴", False
    if has("车位|parkingnumber|parkingtotal|parkinglot|partition|isareadetail"):
        space = _spaces(t)
        if space:
            return space, False
    if has("创建纸质优惠券"):
        return "创建纸质优惠券", False
    if has("订单记录接口返回的订单数据|订单记录缺失|订单记录错乱"):
        return "查询订单与实际停车交易核对", False
    if has("缴费完成后.*归零|优惠金额.*为0|outstandingamount为0"):
        return "", True
    if endpoint == "提交缴费" and has("优惠券|coupon|usestatus|商户名称|抵扣原因.*优惠"):
        return "缴费请求中的优惠券清单与抵扣信息", False
    if has("优惠券列表|couponlist") and has("查费|返回"):
        return "核对查费返回的优惠券清单", False
    if has("缺失|缺少|不传|未传|为空|非法|无效|拒绝|不存在|不匹配|非必填.*空|必填.*空|不合法|格式错误|校验失败|传空字符串|传空值|非yyyy"):
        if endpoint == "交易订单查询" and has("begintime|endtime|页码|pagesize"):
            return "订单查询筛选参数与格式校验", False
        if has("非必填|可选|允许为空|可以为空|可为空|传空字符串|传空值|为空可正常处理"):
            return "省略可选字段时的处理", True
        if has("签名|sign|accesscode|鉴权|token"):
            return "请求鉴权与签名异常", True
        if has("返回.*(空列表|无记录)|无在场|数据为空"):
            return "", True
        if has("缺失|缺少|不传|未传|必传|必填|参数|非法|无效|校验失败|不存在|非yyyy"):
            return "请求参数缺失或无效", True
    if has("错误码|messagecode|messagecontent|issuccess|返回status|返回message|失败时|失败后|失败响应|状态码"):
        return "核对响应状态与提示信息", True
    if has("支付通知|缴费通知|onlineorderid|paytime|payway|支付回调"):
        return "接收缴费通知并核对交易信息", False
    if has("缴费成功|交易编号|缴费接口传入|缴费请求|缴费amount|应缴金额amount"):
        if has("应缴|实缴|抵扣|amount"):
            return "提交缴费时核对应缴、实缴和抵扣金额", False
        return "提交缴费并核对交易标识", False
    if has("停车记录中|停车记录.*非必填|非必填.*(传递|字段)"):
        return "核对停车记录的可选字段", True
    if has("出场返回"):
        return "核对出场时的停车费与优惠明细", False
    if has("优惠券|抵扣券|纸质券|电子券|coupon|isauto|usestatus|maxtime|maxprice|favorabletype|每辆车.*优惠"):
        coupon = _coupon(t)
        if coupon and not has("应缴费用|应缴金额|actualamount"):
            return coupon, False
    if has("金额|停车费|费用|应缴|已支付|待支付|parkingfee|amount|需缴费"):
        money = _money(t, endpoint)
        if money:
            return money, False
    if has("入参|传入车牌号码|查费接口传入") and has("查费"):
        return "车牌查费请求中的车牌与车场信息", False
    if has("返回|传递|落库|字段|必填|必传|可选"):
        if has("省市|车场地址|公司地址|经度|纬度|车场层级|车场状态|车场名称|车场编号|车场属性|创建时间|删除时间"):
            return "核对车场基础信息", True
        if has("车牌查费|查费返回") and has("临时停车卡号|入场时间|计费时间|停车位|卡号|停车记录|图片地址|最后一次缴费时间"):
            return "查费时核对停车记录和计费时段", False
        if has("入场时间|计费时间|停车卡号|停车记录编码|图片地址|停车位|车牌号|入场免费时长|最后一次缴费时间|开始时间"):
            return "核对停车记录和计费时段", True
        if has("订单列表|订单记录|分页|totalcount|pagesize|pageindex|getlist|订单编号|订单号|订单id"):
            return "交易订单查询与分页", True
    return "", True


def _branch(t):
    # Different expected outcomes cannot be checked in the same execution.
    failure = re.search("失败|拒绝|禁止|拦截|不通过|不可用|不允许|报错", t)
    success = re.search("成功|可正常|允许通过", t)
    if failure and success:
        return "正反校验"
    if failure:
        return "异常"
    return ""


def _variant(t):
    values = set(re.findall(r"\d+(?:\.\d+)?(?:积分|分钟|小时|元|%)", t))
    boundary = _first(t, (("恰好|正好|刚好", "临界值"), ("超过|超出|大于", "超出"),
                          ("少于|小于|不足|低于", "不足"), ("以内|分钟内", "范围内")))
    channels = set(re.findall("微信扫码枪|支付宝扫码枪|工行|建行|农行|银联|支付宝|微信支付|现金支付|扫码枪", t))
    return tuple(sorted(values)), boundary, tuple(sorted(channels))


def _scene(row, names):
    t = _text(row["point"])
    doc, span = _source(row)
    endpoint = names.get((doc, span), "")
    operation = (row.get("operation") or "").strip()
    obj = (row.get("business_object") or "").strip()
    ticket = ticketing_rules.inspect(row)
    if ticket and ticket.standalone:
        return "", ""
    if ticket and ticket.stage:
        route, _, label = ticket.stage
        source = (row.get("source") or "").split(" · ", 1)[0]
        return label, (source, route, obj, operation, ticket.variants)
    # Prefer an explicit structured operation over guessing from a shared noun.
    if obj and operation and len(operation) >= 3:
        return (obj + " · " + operation, "结构化操作")
    if row["refinement"]["system"] in {"通用", "未分类", ""} and not re.search(
            "停车|车位|车牌|车场|车票查费|停车费|缴费", t):
        return "", ""
    if not doc:
        name = _parking_rules(t)
        if name:
            return name, "业务流程"
    name, scoped = _document(t, endpoint)
    if name and scoped:
        if not span:
            return "", ""
        # Link adjacent evidence windows only for an unambiguous named operation.
        if endpoint in {"车牌算费", "缴费通知", "扫码进出场", "交易订单查询", "车位查询", "车辆打折",
                        "取消车辆打折", "查询通道待行车辆", "提交缴费", "车牌在场查询"}:
            span = endpoint
        return (endpoint + " · " if endpoint else "") + name, span
    return name, "业务流程"


def aggregate(items):
    """Partition each in-scope point exactly once; retain order and distinct decisions."""
    rows = [r for r in items if not r.get("exclusion")]
    names = _window_names(rows)
    groups = {}
    for row in rows:
        info = row["refinement"]
        title, scope = _scene(row, names)
        text = _text(row["point"])
        if not title or info.get("manual") or row.get("split_from"):
            key = ("single", row["id"])
        else:
            values, boundary, channels = _variant(text)
            if title in {"按停车时长计算分段费用", "缴费后离场宽限期与超时补费"}:
                values = tuple(dict.fromkeys(re.findall(r"\d+(?:\.\d+)?(?:分钟|小时|元)", text)))
            if title in {"单笔订单的积分抵扣上下限", "积分抵现票价门槛"}:
                boundary = ""
            if title.endswith(("请求参数缺失或无效", "请求鉴权与签名异常", "省略可选字段时的处理")):
                branch = ""
            else:
                branch = _branch(text)
            vehicle = _first(text, (("非临时车", "非临时车"), ("临时车", "临时车"), ("储值车", "储值车"), ("无牌车", "无牌车")))
            key = (info["system"], info["decision"], row.get("action"), bool(row.get("selected")),
                   _source(row)[0], scope, title, branch, values, boundary, channels, vehicle,
                   _text(row.get("precondition")), _text(row.get("clarification")))
        if key not in groups:
            if key[0] != "single":
                qualifiers = [s for s in (vehicle, boundary, *values, *channels, branch) if s and s not in title]
                if qualifiers:
                    title += "（" + "、".join(qualifiers) + "）"
            groups[key] = dict(id=f"S{len(groups)+1:03}", title=title, system=info["system"],
                               decision=info["decision"], priority=info["priority"], point_ids=[])
        group = groups[key]
        group["point_ids"].append(row["id"])
        group["priority"] = min(group["priority"], info["priority"])
    by_id = {r["id"]: r for r in rows}
    results = list(groups.values())
    for group in results:
        if len(group["point_ids"]) == 1:
            group["title"] = by_id[group["point_ids"][0]]["point"]
    ready = sum(g["decision"] == "保留" for g in results)
    singles = sum(len(g["point_ids"]) == 1 for g in results)
    return dict(original=len(rows), total=len(results), ready=ready, pending=len(results) - ready,
                grouped=len(results) - singles, singles=singles, groups=results)
