"""Local, cumulative scope estimates. Classify whole review entries, never edit their checks."""
import re

from . import ticketing_rules


_TIERS = {
    "smoke": ("冒烟测试", "核心交易、计费核对和会造成错扣、重复支付或错误放行的异常。"),
    "standard": ("标准测试", "含冒烟、全部 P0、主要业务流程、关键边界、权限和回归。"),
    "full": ("完整测试", "全部在审范围，含一般字段、可选分支、兼容性和展示细节。"),
}


def _rules(*pairs):
    return tuple((re.compile(pattern, re.I), reason) for pattern, reason in pairs)


# A specific failure can outweigh a low field-level priority. Avoid inferring a
# payment flow from a field description that merely mentions another operation.
_BLOCKERS = _rules(
    (r"重复(?:扣款|扣费|支付|缴费|退款|核销|入账)|二次扣款|(?:支付|缴费|退款).{0,16}幂等|"
     r"同一?车牌.{0,16}多(?:个)?账号.{0,10}(?:支付|付款)|同一?车牌.{0,16}同时(?:唤起)?支付",
     "阻断重复支付或重复入账"),
    (r"(?:支付|缴费|退款)(?:通知|回调).{0,30}(?:鉴权|签名|验签|未授权|伪造|认证失败)|"
     r"(?:伪造|未授权|验签失败|AccessCode.{0,12}(?:缺失|错误|无效)).{0,22}(?:支付|缴费|退款)(?:通知|回调)|"
     r"(?:支付|缴费)通知.{0,32}(?:订单|OrderID).{0,26}不一致",
     "防止无效通知或错误订单入账"),
    (r"(?:金额|实付|应付|Amount).{0,52}(?:单位错误|分元混用|不相等|金额不符|多扣|少扣|错扣)|"
     r"(?:错扣|多扣款|少扣款|实付与应付不一致|金额不匹配|金额不符)",
     "付款金额或单位错误会造成错扣"),
    (r"(?:未经授权|未缴费|未支付|黑名单|锁车状态).{0,34}(?:出场|开闸|放行)|"
     r"(?:越权|非法).{0,8}(?:退款|支付|提现|放行)|未授权访问.*(?:个人信息|敏感数据)",
     "阻断未授权交易、访问或错误放行"),
)
_CORE = _rules(
    (r"^车牌缴费·.*→.*(?:确认支付|核验出场|核对缴费通知)|"
     r"(?:标准功能|主流程|完整流程).{0,24}车牌查费.缴费.出场|车牌查费.缴费.出场.{0,10}(?:走通|成功完成)",
     "验证从查费到支付或离场的核心流程"),
    (r"按车票查费.{0,38}(?:停车总费用|待支付金额).{0,36}(?:已支付|已付|优惠)|"
     r"查费时核对总额、优惠、已付和待付金额|提交缴费时核对应缴、实缴和抵扣金额",
     "核对查费或缴费金额，防止应付金额错误"),
    (r"^停车用券·.*核对应缴.*核销|^车道码缴费·.*→支付",
     "验证影响实付金额的缴费路径"),
    (r"(?:核心|主流程|端到端).{0,10}(?:下单|支付|购票|退款|登录|核销|结算)|"
     r"(?:下单|支付|购票|退款|登录|核销|结算).{0,10}(?:主流程|完整流程)|"
     r"(?:下单|购票|创建订单).*→.*(?:支付|付款)",
     "验证核心业务能否完成"),
)
_STANDARD = _rules(
    (r"跳价|跨段计费|超时免费时长|算费规则|(?:停车|缴费|离场|出场|计费).{0,20}(?:宽限|超时|补缴|重新计费|免费时长|超出|分钟|小时|免费|无需缴费)|"
     r"无牌车.*(?:费用|缴费|出场)|零元放行|自动抬闸|直接开闸|远程开闸|车位释放|手动出场",
     "计费临界值或通行条件会改变用户结果"),
    (r"(?:签名|AccessCode).{0,18}(?:错误|失败|缺失|拒绝|无效|未传)|鉴权|签名异常|越权|未授权|拒绝访问|数据泄露|跨租户|隔离校验|非HTTPS请求|权限不足|重复提交|回滚",
     "核对访问权限、数据隔离或失败恢复"),
    (r"缴费(?:业务)?流程|缴费请求可正常处理|缴费通知|支付通知|支付回调|退款失败|库存不足|订单状态|支付状态|交易失败|"
     r"应缴金额|实付金额|待支付金额|金额精度|资金损失|金额计算|核销失败|"
     r"(?:分区|剩余|占用|车位数).{0,20}(?:一致|落库|同步)|优惠券.{0,14}(?:有效期|到期)|多券叠加|优惠金额.{0,14}上限|余额不足|抵扣上限",
     "核对交易结果、关键数据或业务限制"),
)


def _match(rules, texts):
    for pattern, reason in rules:
        if any(pattern.search(text) for text in texts):
            return reason
    return None


def _minimum(flow, scenes, rows):
    # Match each title/check independently, so adjacent steps cannot form a
    # spurious risk phrase. Do not use document titles or unreviewed evidence.
    texts = [flow["title"], *(s["title"] for s in scenes)]
    texts.extend(r["point"] for r in rows)
    texts = [re.sub(r"\s+", "", text) for text in texts]
    notes = [r["refinement"] for r in rows]
    dims = {r.get("dimension") for r in rows}
    priority = flow["priority"]
    if all(n.get("kind") == "风险场景" for n in notes):
        return "standard", "人工保留的风险问题，需复核处理口径"
    reason = _match(_BLOCKERS, texts) or _match(_CORE, texts)
    if reason:
        return "smoke", reason
    if priority == "P0":
        return "standard", "P0 高优先级，纳入标准测试"
    if any(n.get("necessity") in ("必测", "人工保留") or n.get("manual") for n in notes):
        return "standard", "原审核标为必测或人工保留"
    if dims & {"回归影响", "权限", "并发", "并发与幂等"}:
        return "standard", "涉及历史功能回归、权限或并发"
    if flow["kind"] in ("异常", "边界") and any(ticketing_rules.inspect(r) for r in rows):
        return "standard", "核对票务异常或时间边界"
    reason = _match(_STANDARD, texts)
    if reason:
        return "standard", reason
    business = any(n.get("kind") == "业务场景" for n in notes)
    if priority == "P1":
        if flow["kind"] == "业务流程":
            return "standard", "覆盖主要业务流程的关联步骤"
        if business or dims & {"状态流转", "数据一致性"}:
            return "standard", "主要业务规则、状态变化或数据一致性"
        if (flow["kind"] in ("异常", "边界")
                and re.search(r"停车查费|车牌查费|车牌算费|缴费|支付|入场|进出场|出场|放行|扣款|退款|核销", texts[0])
                and not re.search(r"省略可选|非必填", texts[0])):
            return "standard", "主路径上的接口异常或输入边界"
    if priority == "P2" or "兼容性" in dims:
        return "full", "补充低优先级场景或兼容性检查"
    return "full", "补充接口字段、输入组合或次要分支"


def assess(groups, scenes, items):
    """Input indices are validated by the review service before evaluation."""
    by_scene = {s["id"]: s for s in scenes}
    by_point = {r["id"]: r for r in items if not r.get("exclusion")}
    ratings = {}
    strategies = {
        key: dict(title=title, summary=summary, total=0, ready=0, pending=0, point_count=0, ready_points=0)
        for key, (title, summary) in _TIERS.items()
    }
    levels = tuple(_TIERS)
    for group in groups:
        members = [by_scene[k] for k in group["scene_ids"]]
        rows = [by_point[pid] for s in members for pid in s["point_ids"]]
        minimum, reason = _minimum(group, members, rows)
        ratings[group["id"]] = dict(minimum=minimum, reason=reason)
        ready = group["decision"] == "保留"
        for key in levels[levels.index(minimum):]:
            result = strategies[key]
            result["total"] += 1
            result["ready" if ready else "pending"] += 1
            result["point_count"] += len(rows)
            if ready:
                result["ready_points"] += len(rows)
    return dict(original=len(groups), ratings=ratings, strategies=strategies)
