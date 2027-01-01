"""One tool-free rewrite attempt for selected, directly evidenced draft scenarios."""
import re

from fastapi import HTTPException

from ..domain.enums import MatrixAction
from ..domain.text_rules import (
    MANUAL_DECISION_RE,
    NEGATION_RE,
    UNCERTAIN_RE,
    extract_anchors,
    extract_numbers,
    find_rule_conflicts,
)
from . import advice, decision_scope, qa_model, resolution
from .turn_guard import StaleTurn

_UI = re.compile(r"页面|按钮|输入框|下拉框|菜单|弹窗|点击|刷新|保存|提交表单|回显|弹出提示")
_CONFIG = re.compile(r"配置|凭据|密钥|键值|参数|端口|协议|证书|设置|应用标识|[|].+[|]")
_MASK = re.compile(r"【已脱敏[^】]*】|\[已脱敏[^\]]*\]|\*{3,}")
_FORBIDDEN = re.compile(
    r"https?://|[<>\x00-\x08\x0b-\x1f]|[a-zA-Z0-9_~.-]{32,}|\S+@\S+|"
    r"(?:明文|真实|实际)(?:密钥|口令|密码)|(?:密钥|口令|密码|secret).{0,6}明文|"
    r"(?:显示|复制|粘贴|记录|输出|打印).{0,8}明文|"
    r"(?:密钥|密码|secret|token)\s*[:=：]\s*\S+", re.I)
_PROTECTED = re.compile(r"密钥|口令|凭据|脱敏|敏感|加密|受控|安全|授权|保护|掩码")
_TABLE = re.compile(r"\|\s*[^|]+?\s*\|\s*([^|]+?)\s*\|")
_BRANCH = re.compile(r"或(?:者|由|按)|随机|否则|另行|新增|增加|删除|扣除|重置|改写|禁用|移除|管理员授权")
_AMBIGUITY = re.compile(r"需要决策|规则冲突|资料冲突|规则矛盾|业务取舍|需产品确认|未授权数据")


def unsupported_ui(text, source):
    return _CONFIG.search(source) and any(term not in source for term in _UI.findall(text))


def eligible(draft, pins, issues, documents):
    """A generated point, history and candidate rules cannot establish new business facts."""
    if (not issues or len(pins) != 1 or draft.get("point_ids") != [pins[0]["id"]]
            or any(_AMBIGUITY.search(msg) for msg in issues)
            or any(step.keys() - {"step", "expected", "level"} or step.get("level")
                   for step in draft.get("steps", []))):
        return False
    p = pins[0]
    source = p["source_sentence"]
    if (not source or p.get("unclear") or p.get("exclusion") or p.get("clarification")
            or not p.get("selected") or p["action"] != MatrixAction.CREATE or p["evidence"] or p["references"]
            or MANUAL_DECISION_RE.search(p["point"]) or UNCERTAIN_RE.search(p["point"])
            or find_rule_conflicts(p, [dict(id="source", text=source)])):
        return False
    docs = documents()
    # For a masked key/value pair the alias is not a technical term. Validate the full
    # field label against the point; the value must remain a protected comparison.
    subject = p["point"]
    table = _TABLE.fullmatch(source.strip())
    if table and _MASK.fullmatch(table[1]):
        label = source.split("|")[1].strip()
        if not re.search(r"(?<![a-z0-9])" + re.escape(label) + r"(?![a-z0-9])", subject, re.I):
            return False
        subject = label
    return any(resolution.verify_citation(dict(source=k, quote=source), subject, docs)
               for k, doc in docs.items() if source in doc["text"])


def suggestions(items):
    """Reject unknown or repeated IDs. No speculative model data reaches a saved draft."""
    try:
        result = qa_model.ask("repair", {"items": items})
    except (HTTPException, StaleTurn):
        raise
    except Exception:
        return None
    if not isinstance(result, dict) or set(result) != {"repairs"} or not isinstance(result["repairs"], list):
        return None
    allowed = {i["draft"]["draft_id"] for i in items}
    rows = {}
    for row in result["repairs"]:
        key = row.get("draft_id") if isinstance(row, dict) else None
        if not isinstance(key, str) or key not in allowed or key in rows:
            return None
        rows[key] = row
    return rows


def _valid(text, limit):
    return (isinstance(text, str) and 0 < len(text.strip()) <= limit
            and not (_FORBIDDEN.search(text) or _MASK.search(text) or UNCERTAIN_RE.search(text)))


def candidate(original, row, pin, confirmed):
    """Only change editable prose. A correction cannot set identity, approval, links or scope."""
    if (set(row) != {"draft_id", "title", "precondition", "steps"}
            or not isinstance(row["steps"], list) or not 1 <= len(row["steps"]) <= 8):
        return None, "草稿结构不符合要求"
    if not _valid(row["title"], 160) or not _valid(row["precondition"], 420):
        return None, "标题或前提含敏感、未明确或无效内容"
    steps = []
    ignored = decision_scope.terms(confirmed)
    for step in row["steps"]:
        if not isinstance(step, dict) or set(step) != {"step", "expected"}:
            return None, "步骤结构不符合要求"
        if any(not _valid(value, 420) for value in step.values()):
            return None, "步骤含敏感、未明确或无效内容"
        steps.append(dict(step, level=0))
    fields = [row["title"], row["precondition"], *(v for step in row["steps"] for v in step.values())]
    text = " ".join(fields)
    source = pin["source_sentence"]
    evidence = _MASK.sub("", source)
    expected = " ".join(s["expected"] for s in steps)
    # Do not use a rewrite to bypass the exact-action repair path or change polarity.
    if pin.get("operation") and pin.get("expected") and not any(
            step["step"] == pin["operation"] and step["expected"] == pin["expected"] for step in steps):
        return None, "未保留明确的操作和预期"
    if bool(NEGATION_RE.search(evidence)) != bool(NEGATION_RE.search(expected)):
        return None, "预期与原句的肯定或否定表述不一致"
    if table := _TABLE.fullmatch(source.strip()):
        # In a key/value table the field name alone cannot ground a different value.
        value = table[1]
        if not _MASK.search(value) and advice.norm(value) not in advice.norm(expected):
            return None, "预期缺少来源字段或取值"
        if any(term not in source for term in _BRANCH.findall(expected)):
            return None, "预期增加无依据的分支"
    terms = extract_anchors(evidence)
    if not terms or not terms.intersection(extract_anchors(expected)):
        return None, "预期缺少来源字段或取值"
    if any(decision_scope.excluded(value, ignored) for value in fields):
        return None, "修订涉及已排除的范围"
    if unsupported_ui(text, source):
        return None, "修订仍包含无依据的交互"
    if extract_numbers(text) - extract_numbers(evidence):
        return None, "修订包含无依据数字"
    if find_rule_conflicts(dict(expected=expected), [dict(id="source", text=source)]):
        return None, "修订与来源规则冲突"
    if _MASK.search(source) and not _PROTECTED.search(text):
        return None, "未说明如何安全地核对受控数据"
    changes = dict(title=row["title"].strip(), precondition=row["precondition"].strip(), steps=steps)
    if all(original.get(k) == v for k, v in changes.items()):
        return None, "修订未改变草稿"
    return dict(original, **changes), ""
