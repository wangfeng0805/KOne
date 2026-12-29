"""Auditable, local-only triage of completed coverage. Rows are never rewritten or deleted."""
import logging
import re
import unicodedata
from collections import Counter, defaultdict
from difflib import SequenceMatcher

import numpy as np

from ..config import settings
from ..models import Attachment
from . import decision_scope, ticketing_rules

log = logging.getLogger(__name__)
_SYSTEMS = {"深富士": ("深富士", "富士智能"), "博思高": ("博思高",), "飞进": ("飞进",)}
_HEADING = re.compile(r"(?im)^(?:[ \t]*\d+(?:\.\d+)+[. \t]*[\u4e00-\u9fff]|[| ]*接口名称[ |]).{0,72}$")
_SPAN = re.compile(r"字符 (\d+)[–-](\d+)")
_FIELDS = ("business_object", "precondition", "operation", "expected", "clarification")


def _attachments(db, job):
    return db.query(Attachment.filename, Attachment.extracted_text, Attachment.source_type).filter(
        Attachment.id.in_(job.state.get("attachment_ids", [])), Attachment.uploaded_by == job.owner)


def task_dates(db, job):
    dates = defaultdict(set)
    for name, text, _ in _attachments(db, job).filter(Attachment.source_type == "zentao_task"):
        dates[name].update(re.findall(r"(?<!\d)20\d{6}(?!\d)", text or ""))
    return {name: next(iter(days)) for name, days in dates.items() if len(days) == 1}


def document_sections(db, job):
    """Only use stored headings with an unambiguous filename. No new attachment reads."""
    sections = {}
    for name, text, _ in _attachments(db, job):
        if name and name.lower().endswith((".doc", ".docx", ".pdf", ".md")):
            sections[name] = [] if name in sections else [
                (m.start(), m[0].strip()) for m in _HEADING.finditer((text or "").strip())]
    return sections


def _vendors(text):
    return {name for name, aliases in _SYSTEMS.items() if any(alias in text for alias in aliases)}


def _route(row, by_day, dates, parking):
    if not parking:
        return "通用", ""
    source = row.get("source", "").split(" · ")[0]
    explicit = _vendors(source)
    subject = _vendors(row["point"])
    day = dates.get(source)
    from_task = by_day.get(day, set())
    if len(subject) > 1 or (explicit and subject and explicit != subject):
        return "跨系统通用", "涉及多家系统"
    if len(explicit) == 1:
        return next(iter(explicit)), "富士智能文档归入深富士" if "富士智能" in source else "来自文档或任务标题"
    if len(subject) == 1:
        return next(iter(subject)), "测试点指明系统"
    if len(from_task) == 1:
        return next(iter(from_task)), f"按任务日期 {day} 归组"
    return "跨系统通用", "未限定单一系统"


def _section(source, sections):
    name, _, rest = source.partition(" · ")
    span = _SPAN.search(rest)
    if not span:
        return "", ""
    start, end = int(span[1]) - 1, int(span[2])
    # Never infer the section when a slice straddles an endpoint change.
    section = ""
    for offset, heading in sections.get(name, []):
        if offset >= end:
            break
        section = heading if offset <= start else ""
    return section, f"{name} · {section or span[0]}"


# Apply the parking integration profile only when the confirmed scope calls for it.
_OTHER = (
    (r"人员|组织|部门|身份证|学历|婚姻|人脸|员工|指纹|黑名单|白名单|电梯|门禁|考勤|人行|访客|性别|工号|人时区", "人员、组织或通行管理"),
    (r"固定临停|长租|储值卡|充值|月卡|月租|年卡|续租|延期缴费", "长租与储值业务"),
    (r"立体车库|车位锁|锁车|解锁车辆|lockstatus|充电桩|充电引导|开放充电|充电指引|VIP车位|设备|楼层|相机|抓拍|分润|无牌车二维码", "专项车场服务"),
    (r"商品积分|积分获赠|获赠积分|成长值|获赠规则|生日福利|项目积分获赠|商城商品", "积分发放或其他会员业务"),
    (r"新增车场|修改车场|更新车场|删除车场|添加车场|车场新增", "车场基础档案维护"),
)
_CRITICAL = re.compile(
    r"重复支付|停车时长.*(?:免费|计费)|重复扣|重复缴|幂等|防重|超时.*(?:费用|计费|查费|支付)|(?:查费|支付|缴费).{0,12}出场|放行|"
    r"金额字段.*一致|金额.{0,12}(?:元|分|计算|精度|正确|一致|优惠|已支付)|抵扣金额|应缴|应付|待支付金额|错账|越权|串单|隔离|"
    r"退款金额|未支付.*出场|多账号.*支付|同时唤起支付|签名.{0,12}(?:篡改|伪造)|(?:重复|并发).{0,12}提交")
_IMPORTANT = re.compile(
    r"车位|查费|算费|计费|缴费|支付|优惠|积分抵|折扣|绑[定车]|车牌|分区|出场|抵现|退费|取消|回调|"
    r"保存|失败|拒绝|异常|限制|权限|边界|冲突|生效|超时|鉴权|签名|并发|落库|丢失|核销|对账")
_TECH_ONLY = re.compile(
    r"用例版本字段|用例的版本|分批分析剩余|验收标准为空|依次完成对接|接口文档附件|文档适用|"
    r"文档.{0,10}(?:版本|修订|目录|作者|日期|章节|可读性)|(?:接口名称|接口描述).{0,10}(?:一致|为)|"
    r"请求方式|请求路径|请求方法|请求地址|接口地址|返回类型|content-type|https?://|请求示例|示例报文|"
    r"示例代码|文档结构|大小写转换|接口文档.{0,6}(?:可查|正确性)|命名规范", re.I)
_BEHAVIOR = re.compile(
    r"落库|入库|生效|拒绝|拦截|失败|报错|错误|不允许|提示|异常|缺失|影响|重复|重试|幂等|超时|"
    r"重算|重新计|重新查|重新缴|允许.*(?:支付|使用)|校验不通过|篡改|重放|伪造|不一致|实际.{0,8}一致|"
    r"分区.*(?:车位|数量)|车位.*(?:数量|一致|总数)|扣款|抵扣|可用范围|分转元|精度|换算|计费|放行|"
    r"待支付金额|应缴|应付|优惠金额|支付金额|实付|金额.{0,18}(?:元|分|单位|计算|正确|一致)|"
    r"不被接受|不被允许|正确保存|可正常处理|正常缴费|对应车辆|记录.{0,12}(?:关联|匹配)|"
    r"可用于.{0,10}(?:查费|缴费|出场)|优惠.{0,24}(?:可使用|可用|限制使用|被使用)|"
    r"单位.{0,6}(?:分|元)|车牌查费|支付成功|缴费成功|出场成功|是否.{0,8}(?:可用|允许|生效)|"
    r"优惠券.{0,10}(?:可用|使用|叠加|同享|取消|有效|过期)|最大优惠|至少|超过|不产生|越权")
_FIELD = re.compile(
    r"[a-zA-Z]{2,}|字段|类型|取值|必填|可选|必传|传入|传递|返回|枚举|编码|映射|标识|参数|"
    r"格式|时间戳|拼接|签名|结构|序列化|接口调用|支持.{0,5}协议|对象|示例|长度|属性")


def _disposition(row, text, section, doc, scope, parking, db_only):
    """Return an in-scope kind or a reason for not making this a standalone test."""
    if row.get("exclusion"):
        return "人工排除", "已排除", "沿用已有排除决定"
    if row.get("confirm_new") and (row.get("source") or "").startswith("风险提示"):
        return "风险场景", "", ""
    if (row.get("source") or "").split(" · ")[0] in ("范围检查", "风险提示") or row.get("dimension") == "范围确认":
        return "评审提示", "仅参考", "分析进度或通用澄清问题，未给出独立的业务操作和结果"
    if parking:
        if (not row.get("clarification") and re.search(r"SSO(?:未开启|关闭)", text, re.I)
                and "支付" in text and "多" in text):
            return "业务场景", "待确认", "请核对关闭多账号支付后应隐藏提示还是同时拦截支付"
        if db_only and re.search("车位", text) and re.search("呈现|展[示现]|显示", text) and not re.search(
                r"不(?:予|再|需要)?(?:呈现|显示|展[示现])|无需.{0,6}展示", text):
            if "落库" in text and not re.search(r"是否|需与前端确认", text):
                return "接口校验", "待确认", "保留车位落库校验，请去掉与确认口径相冲突的展示预期"
            return "范围外", "范围外", "已确认车位数只校验落库，前端展示不在本次范围"
        for pattern, label in _OTHER:
            if re.search(pattern, scope, re.I):
                continue
            if re.search(pattern, text + " " + section, re.I):
                if re.search(r"车位数|剩余车位|占用车位|分区车位|查费|停车总费|待支付金额|超时再计费|缴费.{0,6}出场|出场.{0,5}缴费", text):
                    continue
                return "范围外", "范围外", f"{label}不在已确认的停车对接范围"
    if parking and doc and re.search(r"联系人|联系电话|邮编|时区|邮件地址|创建人|修改人|操作人|修改时间", text):
        return "技术说明", "仅参考", "车场描述属性，不单独验证停车交易"
    if _TECH_ONLY.search(text) and not _BEHAVIOR.search(text):
        return "技术说明", "仅参考", "文档、排期或协议说明，不单列业务测试"
    if doc and parking and re.search(r"接口接入规则说明|按.*业务API接口文档完成|目录|面向.{0,10}工程师|文档.*修订", text):
        return "技术说明", "仅参考", "文档阅读或接入说明，缺少独立的业务验收结果"
    if doc and parking and _FIELD.search(text) and not _BEHAVIOR.search(text):
        return "技术说明", "仅参考", "仅描述字段、格式或接口约定，作为联调参考"
    if doc or re.search("接口|鉴权|签名|回调|字段|参数", text):
        return "接口校验", "", ""
    return "业务场景", "", ""


def _priority(text, dimension, kind):
    if _CRITICAL.search(text) or dimension in ("并发", "并发与幂等", "权限"):
        return "P0", "必测", "影响资金、通行或访问权限"
    if re.search(r"展示位置|标签|文案|排序|页面布局|提示语|说明展示|地址展示|说明页面|展示|显示|查询入口", text) and not re.search("计费|查费|优惠|车位|生效|失败|金额|订单", text):
        return "P2", "建议测", "展示与易用性"
    if _IMPORTANT.search(text) or dimension in ("主流程", "异常", "状态流转", "数据一致性", "功能"):
        return "P1", "应测", "业务规则、接口结果或数据一致性"
    return "P2", "建议测", "辅助场景或兼容性"


def _vectors(texts):
    if not texts or (settings.EMBED_PROVIDER or "auto").lower() not in ("local", "auto"):
        return None
    from . import llm
    from ..ai_platform.data_safety import redact_batch
    try:
        model = llm.local_embedder(offline_only=True)
        if model is None:
            return None
        vectors = model.encode([s[:2000] for s in redact_batch(texts)], batch_size=32,
                               normalize_embeddings=True, show_progress_bar=False)
        return np.asarray(vectors, dtype=np.float32)
    except Exception as exc:  # no retry via remote providers
        log.warning("Point matching using local rules only (%s)", type(exc).__name__)
        return None


_ALIASES = (
    (r"停车场系统优惠金额|停车场优惠金额", "车场优惠金额"),
    (r"离场", "出场"), (r"车位数量|车位数", "车位"), (r"停车场地", "停车场"),
    (r"按后台配置|根据配置|按照配置", "按配置"), (r"前端页面|页面上", "页面"),
    (r"显示|呈现", "展示"), (r"抵现|兑换抵扣", "抵扣"),
    (r"再计费|重新产生费用|重新计算费用", "重新计费"), (r"用户月内修改|用户每月修改", "用户月修改"),
    (r"是否正确|可观察结果为|可观察结果|校验|验证|检查|确认|正确|正常", ""),
)
_GUARDS = re.compile(
    r"[a-zA-Z_][a-zA-Z_0-9.-]*|[+-]?\d+(?:\.\d+)?(?:%|元|积分|分钟|小时|天|秒|个|次|人|分)?|"
    r"[<>≤≥=]+|超时|过期|未绑定|未提前|未支付|已支付|待支付|未缴|已缴|开启|关闭|启用|停用|同时|"
    r"失败|异常|成功|错误|超出|超过|不足|不满|小于|大于|等于|以内|以上|以下|之前|之后|不允许|"
    r"无效|有效|非空|为空|缺失|重复|多次|撤销|取消|上限|下限|最高|最低|全部|部分|"
    r"恰好|正好|刚好|含边界|低于|高于|对外|对内|内部|外部|扫码枪|微信|支付宝|工行|建行|农行|银联|"
    r"进入|登录|登出|新增|编辑|修改|删除|查询|退款|转赠|充值|游客|商家|个人|企业|线上|线下|"
    r"开元|陕西|爱乐|分区|入场|出场|无牌|有牌|月卡|临时|管理员|游客|拒绝|禁止|未|不|仅|无|有|否|[是否]可")
_HIGH_RISK = re.compile(r"未|不|超时|失败|错误|禁止|异常|边界|另[外一]|不同账号|额外|优惠|取消|重复|部分|退款")


def _normalize(text):
    text = unicodedata.normalize("NFKC", text).lower()
    for pattern, replacement in _ALIASES:
        text = re.sub(pattern, replacement, text)
    return re.sub(r"[^\w%+<>≤≥=.-]+", "", text)


def _parking_intent(text):
    """Equivalences for unqualified acceptance flows, never their exception branches."""
    if re.fullmatch(r"(?:验证)?(?:飞进|深富士|博思高)(?:停车场对接（(\d+)个停车场）|(?:\d+)个停车场系统对接完成，可观察结果为(?:\d+)个.+停车场均对接可用)", text):
        return re.search(r"\d+", text)[0] + " 个车场对接可用"
    if re.fullmatch(r"(?:验证)?(?:飞进|深富士|博思高)停车场(?:系统)?对接(?:完成，可观察结果为(?:飞进|深富士|博思高)对接可用)?", text):
        return "单系统对接可用"
    if re.search(r"标准功能|全流程", text) and all(x in text for x in ("车牌查费", "缴费", "出场")):
        if not _HIGH_RISK.search(text) and not re.search(r"\d|超期|错误|拒绝|多次|逾期|其他|微信|支付宝|现金", re.sub(r"文档V\d+", "", text)):
            return "标准查费缴费出场"
    if re.search(r"查费", text) and all(x in text for x in ("总费用", "优惠金额", "已支付金额", "待支付金额")):
        if not re.search(r"计算|减|超时|扣减|一致|重新|[=\d]|异常|为零|不|单位|精度", text):
            return "查费四项金额"
    if ("SSO开启" in text and "同一车牌" in text and "账号" in text and "支付" in text
            and re.search("小程序.*提示", text) and not re.search(r"不|未|禁止|拒绝|阻止|限制|取消|[0-9]", text)):
        return "开启多账号支付提示"
    if re.search("车票|查费", text) and "超时" in text and re.search("待支付|新增费用", text) and re.search("重新|再[次计]", text):
        if not re.search(r"优惠|折扣|[0-9]|失败|不产生|未支付|不变|为零|免费|变为0|退款|取消|上限|再次支付|不可|不得", text):
            return "缴费后超时重新查费"
    if all(k in text for k in ("总", "剩余", "占用", "车位")) and not re.search(
            r"空|异常|错误|不(?!同)|展示|呈现|校验和|相加|等于|超过|一致|[=\d]|重复|同步", text):
        if re.search(r"分区|区域", text) and re.search("落库|记录[在到]数据库", text):
            return "分区三项车位数落库"
        if not re.search(r"分区|区域|落库", text):
            return "获取三项车位数"
    if "小程序" in text and "标准功能页面" in text and "展示" in text and "配置" in text:
        if not re.search(r"不|未|异常|隐藏|关闭|取消|文案|顺序|跳转|渠道", text):
            return "小程序按配置展示"
    return ""


def _similar(a, b):
    if a == b:
        return True
    if min(len(a), len(b)) < 8 or max(len(a), len(b)) > 500:
        return False
    return SequenceMatcher(None, a, b, autojunk=False).ratio() >= .55


def _matches(rows, notes, domains, parking, tickets):
    active = [i for i, n in enumerate(notes) if n["decision"] in ("保留", "待确认")]
    unique = list(dict.fromkeys(rows[i]["point"] for i in active if not tickets[i]))
    vectors = _vectors(unique) if len(unique) > 1 else None
    index = dict(zip(unique, range(len(unique))))
    keys = {}
    groups = defaultdict(list)
    for i in active:
        row, note = rows[i], notes[i]
        text = row["point"]
        intent = _parking_intent(text) if parking and not domains[i] else ""
        norm = keys[i] = _normalize(text)
        # 锁座编号、座位编号以及不同阶梯的手续费通常高度相似，只合并原文相同的票务点。
        ticket_key = tuple(row.get(k) or "" for k in ("point", "source", *_FIELDS)) if tickets[i] else ()
        # Human clarifications, different expected outcomes, endpoints and thresholds are hard boundaries.
        group = (note["system"], note["decision"], bool(row.get("selected")), row.get("action"),
                 row.get("clarification") or "", tuple(row.get("case_ids") or []),
                 tuple(row.get("evidence_ids") or []), domains[i], ticket_key,
                 tuple(sorted(set(re.findall(r"[a-zA-Z_][a-zA-Z0-9_]*",
                       row["source"].split(" · ")[-1].lower())))) if domains[i] else (),
                 intent or (row.get("dimension"), tuple(sorted(_GUARDS.findall(norm)))))
        groups[group].append(i)
    for group, members in groups.items():
        if len(members) < 2:
            continue
        intent = group[-1] if isinstance(group[-1], str) else ""
        # Compare only against surviving representatives. Never collapse chains of weak neighbours.
        leaders = []
        for i in sorted(members, key=lambda k: (notes[k]["priority"], -sum(bool(rows[k].get(f)) for f in _FIELDS),
                                                -len(keys[k]), k)):
            best = None
            for j in leaders:
                if any(rows[i].get(k) and rows[i][k] != rows[j].get(k) for k in _FIELDS):
                    continue
                if keys[i] != keys[j] and not intent and any(
                        (rows[i].get(k) or "") != (rows[j].get(k) or "") for k in _FIELDS):
                    continue
                method, score = "", 0.
                if keys[i] and keys[i] == keys[j]:
                    method, score = "同义规范化后相同", 1.
                elif intent:
                    method, score = f"同一业务场景（{intent}）", 1.
                elif vectors is not None and not tickets[i]:
                    score = float(vectors[index[rows[i]["point"]]] @ vectors[index[rows[j]["point"]]])
                    if score >= .93 and _similar(keys[i], keys[j]):
                        method = f"同一场景，语义相似度 {min(1., score):.1%}"
                if method and (not best or score > best[0]):
                    best = score, method, j
            if best is None:
                leaders.append(i)
                continue
            _, method, j = best
            notes[i].update(decision="合并", duplicate_of=rows[j]["id"], necessity="已合并", reason=method)
            notes[j].setdefault("merged_ids", []).append(rows[i]["id"])
    return vectors is not None


def summarize(annotations):
    counts = Counter(a["decision"] for a in annotations)
    return dict(original=len(annotations), retained=counts["保留"] + counts["待确认"],
                ready=counts["保留"], pending=counts["待确认"], merged=counts["合并"],
                technical=counts["仅参考"], out_of_scope=counts["范围外"], excluded=counts["已排除"])


def evaluate(items, title, confirmed):
    scope = "\n".join(str(s) for s in confirmed.get("selected_scopes") or [])
    parking = bool(re.search(r"停车场|停车缴费|车场对接", (title or "") + scope))
    profile = parking and bool(re.search(r"查费|停车缴费|车场对接", scope))
    db_only = any(isinstance(a, dict) and "车位" in str(a.get("question")) and
                  re.search(r"前端.{0,3}不(?:呈现|展示|显示)", str(a.get("answer")))
                  for a in confirmed.get("answers") or [])
    dates = confirmed.get("_task_dates") or {}
    by_day = defaultdict(set)
    for name, day in dates.items():
        by_day[day].update(_vendors(name))
    ignored = decision_scope.terms(confirmed)
    notes, domains = [], []
    tickets = [ticketing_rules.inspect(row) for row in items]
    for row, ticket in zip(items, tickets, strict=True):
        # 混合需求中的票务点不继承停车厂商，也不套用停车文档的字段降级规则。
        system, basis = _route(row, by_day, dates, parking and not ticket)
        text = " ".join(filter(None, [row.get(k) for k in ("point", *_FIELDS)]))
        section, domain = _section(row.get("source") or "", confirmed.get("_sections") or {})
        doc = domain and not row.get("source", "").startswith(("禅道任务", "禅道需求"))
        domains.append(domain if doc and not (parking and _parking_intent(text) and "标准功能" in text) else "")
        kind, decision, reason = _disposition(row, text, section, doc, scope, profile and not ticket, db_only)
        if decision != "已排除" and decision_scope.excluded(row["point"], ignored):
            kind, decision, reason = "范围外", "范围外", "本次需求已明确忽略该范围"
        if decision == "待确认":
            priority, necessity = "P1", "待评估"
        elif decision:
            priority, necessity = "P3", "无需单测"
        else:
            priority, necessity, reason = _priority(text, row.get("dimension"), kind)
            if ticket and ticket.critical:
                priority, necessity, reason = "P0", "必测", "影响座位并发占用或退票资金"
            elif ticket and (ticket.risk or ticket.stage) and priority == "P2":
                priority, necessity, reason = "P1", "应测", "票务操作、异常或时间边界"
            decision = "保留"
            if row.get("action") == "待确认" or (row.get("unclear") and not row.get("clarification") and not row.get("confirm_new")):
                decision, necessity, reason = "待确认", "待评估", "需要先明确业务规则或可观察结果"
        notes.append(dict(system=system, basis=basis, kind=kind, priority=priority,
                          necessity=necessity, decision=decision, reason=reason))
    semantic = _matches(items, notes, domains, parking, tickets)
    method = f"本地语义匹配（{settings.LOCAL_EMBED_MODEL}）" if semantic else "本地规则匹配（未使用向量）"
    return notes, dict(summarize(notes), method=method + " · 同系统合并")
