"""Index repeated review prompts without dropping issues or changing the approval gate."""
import re


# Titles are safe for the home report. Only the original card contains issue text.
_DATA = re.compile(r"测试数据|测试值|实际录入值|数据来源|脱敏(?:值|标识|占位|密钥)|遮蔽值|测试凭据|字段映射")
_DATA_GAP = re.compile(
    r"需(?:提供|补充|确认|明确)|缺(?:少|失)|未(?:提供|给出|明确)|无法用于|不可用|不能作为|无法作为"
    r"|(?:不能|不可|无法|不得)(?:直接)?(?:使用|输入|录入|填写)"
)
_SECRET = re.compile(r"密钥|秘钥|密码|client\s*secret|令牌|口令", re.I)
_ECHO = re.compile(r"回显|掩码|明文|明码|遮蔽|脱敏显示")
_EDIT = re.compile(
    r"是否可编辑|是展示还是|展示项或录入项|记录/录入|可编辑性|能否编辑|未说明.{0,12}需用户录入"
    r"|可录入或展示|配置项还是(?:仅)?记录|可录入还是|只读还是"
)
_INTERFACE = re.compile(
    r"页面路径|页面入口|配置入口|保存按钮|成功提示|刷新后?回显|保存后?回显|保存交互|点击保存"
    r"|保存操作|配置页|页面操作|管理界面|输入框|交互方式|录入、保存及回显"
)
_UNSUPPORTED = re.compile(
    r"缺(?:少|乏)|无.{0,8}依据|未(?:给出|提及|明确|说明|提供|描述|证明|支持|证实)|没有.{0,6}依据"
    r"|无来源|没有描述|假设|假定|臆造"
)
_STEP = re.compile(r"^第 \d+ 步 · (缺少操作|缺少预期|预期含糊)，")
_AMOUNT = re.compile(r"第 \d+ 步 · 请核实预期数值 ([-\d.]+) 的规则依据")


def _cause(message):
    if message.startswith("草稿使用了正文图片识别的地址"):
        return "原图地址核对", ""
    if re.match(r"与第 \d+ 条草稿(?:同名|疑似重复)", message):
        return "重复场景与测试点归属", ""
    if message.startswith("脱敏占位符不能作为"):
        return "脱敏占位符误用", ""
    if _DATA.search(message) and _DATA_GAP.search(message):
        return "可用测试数据", ""
    # A field named after a secret can also describe metadata, such as its expiry.
    if _EDIT.search(message):
        return "字段能否编辑", ""
    if _SECRET.search(message) and _ECHO.search(message):
        return "敏感信息回显", ""
    if _INTERFACE.search(message) and _UNSUPPORTED.search(message):
        return ("入口与访问权限" if "权限" in message else "页面操作依据"), ""
    if "回显" in message and re.search(r"未在.{0,12}明确|是否为系统标准功能|未说明回显|缺少回显依据", message):
        return "普通字段回显依据", ""
    if step := _STEP.match(message):
        return step[1], ""
    if number := _AMOUNT.fullmatch(message):
        return "预期数值依据", number[1]
    # Unrecognised messages only match verbatim.
    return "其他核对项", message


def groups(issues):
    """Stable zero-based indices preserve both per-draft and cross-draft messages."""
    result = {}
    for index, issue in enumerate(issues):
        key = _cause(issue["message"].strip())
        result.setdefault(key, dict(title=key[0], indexes=[]))["indexes"].append(index)
    return list(result.values())
