"""无状态文本解析、引文边界、数值提取与显式规则冲突检测（供覆盖矩阵、澄清、自检与修复共用）。"""
from decimal import Decimal
import re

SOURCE_BUDGET = 36000
POINT_FIELDS = ("point", "business_object", "precondition", "operation", "expected", "clarification")

OCR_MARK = re.compile(r"\[(?:正文|文档)图片\d+ 识别文字\]|【UI图文字识别】|## 文档内嵌 UI 图文字识别")
ADDRESS_RE = re.compile(r"(?<![a-zA-Z0-9_.-])(?:[a-zA-Z0-9-]+\.){2,}[a-zA-Z0-9-]+(?![a-zA-Z0-9-])")
METADATA_LINE_RE = re.compile(
    r"^(?:禅道需求|禅道研发任务|所属产品|所属模块|需求状态|所处阶段|优先级|关键词|类别|"
    r"任务类型|关联需求|（空）|暂无描述|https?://|#{1,6}\s)"
)
UUID_RE = re.compile(r"(?<![a-zA-Z0-9])[0-9a-f]{8}(?:[-–—][0-9a-f]{4}){3}[-–—][0-9a-f]{12}(?![a-zA-Z0-9])", re.I)
NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
VALUE_UNIT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(%|元|天|小时|分钟|秒|MB|GB|次|张|人)(?![A-Za-z])", re.I)

MANUAL_DECISION_RE = re.compile(r"核实地址|冲突|矛盾|取舍|二选一|优先级|是否(?:纳入|覆盖|测试)|本次范围|测试范围|是否排除|选择方案")
UNCERTAIN_RE = re.compile(r"待确认|未知|待定|尚未明确|暂定|未确定|[？?]|冲突|矛盾|建议|可能|二选一|选择.*或")
NEGATION_RE = re.compile(r"禁止|拒绝|不允许|不支持|不能|不可|不得|不应|无需|不需|不收|免收|失败|无权")
SENTENCE_SPLIT_RE = re.compile(r"[。；;！\n]")
GENERIC_ANCHORS = frozenset({"是否", "如何", "什么", "哪些", "允许", "支持", "需要", "可以", "要求", "验证", "测试", "规则"})


def split_lines(body: str):
    """按句末标点与换行切分有效业务正文，跳过元数据头，长句按 1500 字截块。"""
    for line in re.split(r"[\n。；;！]+", body):
        text = line.strip(" \t|•-*")
        if len(text) > 2 and not METADATA_LINE_RE.match(text):
            for i in range(0, len(text), 1500):
                yield text[i:i + 1500]


def image_addresses(docs: dict) -> set[str]:
    """收集正文图片 OCR 段落中识别出的域名/主机地址。"""
    addresses = set()
    for title, body in docs.values():
        if title.startswith("Figma《"):
            addresses.update(ADDRESS_RE.findall(body.lower()))
            continue
        split = OCR_MARK.split(body, maxsplit=1)
        if len(split) == 2:
            addresses.update(ADDRESS_RE.findall(split[1].lower()))
    return addresses


def mask_image_addresses(body: str) -> str:
    """生成阶段遮蔽正文图片 OCR 中的未核实地址，避免误带入不相关草稿。"""
    match = OCR_MARK.search(body)
    if not match:
        return body
    return body[:match.end()] + ADDRESS_RE.sub("〔图片地址待核原图〕", body[match.end():])


def mask_known_addresses(data, addresses):
    """遮蔽从图片原文复制到引文、确认项、草稿等字段的地址，保留本地核对原件。"""
    if not addresses:
        return data
    if isinstance(data, str):
        return ADDRESS_RE.sub(lambda m: "〔图片地址待核原图〕" if m[0].lower() in addresses else m[0], data)
    if isinstance(data, list):
        return [mask_known_addresses(item, addresses) for item in data]
    if isinstance(data, dict):
        return {key: mask_known_addresses(value, addresses) for key, value in data.items()}
    return data


def has_unverified_address(body: str, quote: str) -> bool:
    """判断引文是否仅出自图片 OCR 且包含主机地址/域名。"""
    split = OCR_MARK.split(body, maxsplit=1)
    if len(split) == 1 or quote not in split[1] or quote in split[0]:
        return False
    return bool(ADDRESS_RE.search(quote)) or any(
        quote in line and re.search(r"主机名|服务器地址|\bhost(?:name)?\b", line, re.I)
        for line in split[1].splitlines()
    )


def extract_numbers(text: str) -> set[str]:
    """提取业务数值，先剔除完整 UUID 避免把配置标识片段误判为阈值。"""
    return set(NUMBER_RE.findall(UUID_RE.sub(" ", text or "")))


def extract_anchors(text: str) -> set[str]:
    """提取连续中文双字与英文技术词锚点，用于引文相关性与极性核对。"""
    return (
        set(re.findall(r"(?=([一-鿿]{2}))", text)) - GENERIC_ANCHORS
        | set(re.findall(r"[a-z][a-z0-9_-]+", text.lower()))
    )


def extract_amounts(text: str) -> dict[str, set]:
    """提取同单位数值与手续费收免政策。"""
    values: dict[str, set] = {}
    for number, unit in VALUE_UNIT_RE.findall(text.replace("％", "%")):
        values.setdefault(unit.lower(), set()).add(Decimal(number))
    for fee in re.finditer(
        r"(免收?|不收取?|无需(?:收取|支付)?|扣除|扣收|收取|支付)\s*(?:\d+(?:\.\d+)?[%％元]\s*)?手续费",
        text,
    ):
        free = fee[1].startswith(("免", "不", "无"))
        values.setdefault("手续费政策", set()).add("免收" if free else "收取")
    return values


def find_rule_conflicts(row: dict, rules: list[dict]) -> list[str]:
    """检测显式对立的手续费政策或同单位互不相交的数值冲突。"""
    previous = [(None, extract_amounts(" ".join(row.get(k, "") for k in POINT_FIELDS if k != "clarification")))]
    conflict = set()
    for rule in rules:
        current = extract_amounts(rule["text"])
        for key, amounts in previous:
            if any(current[u].isdisjoint(amounts[u]) for u in current.keys() & amounts.keys()):
                conflict.add(rule["id"])
                if key:
                    conflict.add(key)
        previous.append((rule["id"], current))
    return sorted(conflict)
