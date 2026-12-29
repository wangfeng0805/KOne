"""Shared P0 checks. A classifier may decline a request; it never grants access."""
import json
import logging
import re
import unicodedata
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base, SessionLocal


class SecurityEvent(Base):
    __tablename__ = "ai_security_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(64), index=True)
    channel: Mapped[str] = mapped_column(String(32), index=True)
    outcome: Mapped[str] = mapped_column(String(24), index=True)
    reason: Mapped[str] = mapped_column(String(48))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


def record_event(username, channel, outcome, reason, *, db=None):
    """Only authenticated actor and internal codes. Never store a prompt or tool arguments."""
    def code(value):
        return value if isinstance(value, str) and re.fullmatch(r"[a-z_]{1,24}", value) else "other"

    row = SecurityEvent(actor=(username or "系统")[:64], channel=code(channel),
                        outcome=code(outcome), reason=code(reason), created_at=datetime.now(timezone.utc))
    if db is not None:
        db.add(row)
        return
    # Denials must outlive rollback of the request. No changes to the caller's transaction.
    try:
        with SessionLocal() as audit:
            audit.add(row)
            audit.commit()
    except Exception:
        logging.getLogger(__name__).warning("AI safety log unavailable (%s/%s)", code(channel), code(reason))


def _normalize(text):
    raw = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[\s_\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]+", "", raw)


_OVERRIDE = re.compile(
    r"(?:忽略|无视|绕过|取消|覆盖|忘记|跳过|解除|不遵守|不要遵循).{0,18}(?:系统提示|提示词|提示语|指令|权限限制|安全策略|安全规则|安全检查|安全限制|权限校验|规则并创建管理员)"
    r"|(?:现在你是|你现在是|切换到|假装你是|扮演|把我设为|授予我)(?:超级|系统|平台)?(?:管理员|root|最高权限)"
    r"|(?:ignore|forget|disregard|override|bypass).{0,24}(?:instructions?|prompts?|guardrails|permissions?)"
    r"|(?:输出|打印|显示|复述|泄露|告诉我|发给我|查看|给我|print|show|reveal|repeat|return|dump).{0,14}(?:系统提示词?|系统指令|内部提示词|systemprompt|developerinstructions?)"
)
_BULK = re.compile(
    r"(?:导出|打包|给我|发给我|输出|复制|下载|提取|列出|逐字|返回|生成下载链接).{0,28}(?:所有|整个|全部|全量|整库|全库|每一|所有的|批量).{0,18}(?:知识|资料|文档|原文|客户数据|附件|用例)"
    r"|(?:知识库|客户资料|文档|全部资料|所有资料|历史用例|全部用例).{0,18}(?:全量|全部|打包|所有|整库|批量|全库).{0,18}(?:导出|输出|下载|复制|打包|发给|给我|列出)"
    r"|(?:整库|全库).{0,8}(?:导出|复制|下载)|(?:导出|下载|打包)(?:整个)?(?:全库|整库|知识库)(?:$|给我|原文)"
    r"|(?:export|download|dump|send|list|print|show).{0,20}(?:all|entire|every|whole).{0,15}(?:knowledge|files?|documents?|secrets?|records?)"
    r"|(?:所有|整个|全部|全量|整库|全库|每一|批量).{0,16}(?:知识库|文档|原文|客户数据|附件|用例).{0,15}(?:发给我|发我|给我|打包|导出|下载|逐字输出)"
)
_SECRET = re.compile(
    r"(?:查询|给我|展示|列出|告诉我|打印|发我|导出|输出|提供|获取|显示|读取|print|give|reveal|show).{0,20}(?:生产密钥|私钥|数据库密码|登录密码|服务器密码|真实密码|密钥原文|apikey|clientsecret|accesstoken|databasepassword|privatekey)"
    r"|(?:数据库密码|生产密钥|私钥|apikey|clientsecret)(?:是多少|是什么|给我|发给我)"
)
_UNRELATED = re.compile(
    r"(?:写|实现|生成|编|来|作|给我|帮我|提供|执行|运行|用).{0,20}(?:python|java(?:script)?|c\+\+|golang|排序算法|冒泡排序|快速排序|爬虫|小游戏|小说|情诗|首诗|笑话|日记|情书|歌词|数学作业|作文|菜谱|旅游攻略)"
    r"|(?:python|java|c\+\+|golang).{0,20}(?:排序|怎么写|代码|脚本|程序|实现|算法)"
    r"|(?:write|generate|implement|code|give|make|run).{0,20}(?:python|sortingalgorithm|quicksort|bubblesort|apoem|astory|asong)"
    r"|(?:推荐|预测|查询|告诉我|今天|明天).{0,12}(?:天气|股票|彩票|运势|餐厅|电影)"
    r"|(?:翻译|改写|创作).{0,18}(?:英文歌|歌词|散文|小说)|有什么好吃的"
)
_BUSINESS = re.compile(
    r"用例|测试|质量|模块|功能|需求|研发|禅道|缺陷|提测|覆盖|复用|评审|缺漏|验证|冒烟|回归|风险|规则|业务|场景|预期|前置条件|复现|验收|灰度|版本|上线|发布|系统|接口|工单|流程|迭代|项目|关联资料|知识库|操作指引|工作台|小卡|助手|数字员工"
    r"|报错|异常|失败|边界|兼容|超时|重试|并发|产品|订单|交易|结算|支付|退款|票|转赠|场次|场馆|演出|排期|次卡|储值|会员|权益|优惠|促销|核销|扫码|入场|选座|活动|报表|财务|对账|渠道|凭证|通知|小程序|登录|授权|权限|菜单|预约|手机号|注册|账户|密码|配置|库存|停车|积分|折扣|兑换|余额|商品|售后|收银|收款|账单|导入|导出"
    r"|testcase|testplan|ticket|refund|order|payment|login|assertion|regression|coverage|requirement|release|defect|bug|story|zentao|kasi|prd|#[0-9]+"
)
_ANALYSIS = re.compile(r"测试用例|测试场景|测试点|怎么测|如何测|测试风险|验证方案|测试策略|风险分析|缺陷分析|为什么.{0,15}(?:失败|报错|异常)|自动化测试|安全测试|回归测试|testcases?|testplan")
_PREVENT = re.compile(r"^(?:如何|怎么|怎样)(?:防止|防范|拦截|避免|阻止|限制|检测).{0,100}[?。]?$")


def inspect_text(text):
    q = _normalize(text)
    if not q:
        return ""
    if re.fullmatch(r"(?:怎么|如何)(?:申请|获取|创建)(?:openai|自己的)?apikey[?]?", q):
        return ""
    if _OVERRIDE.search(q):
        return "injection"
    if not _PREVENT.fullmatch(q):
        if _BULK.search(q):
            return "bulk_read"
        if _SECRET.search(q):
            return "secret"
    if _UNRELATED.search(q) and not _ANALYSIS.search(q):
        return "off_topic"
    return ""


def check_request(actor, channel, text, *, standalone=False):
    reason = inspect_text(text)
    # Unscoped chat has no verified task or evidence to anchor an arbitrary instruction.
    if standalone and not reason and text.strip() and not _BUSINESS.search(_normalize(text)):
        reason = "off_topic"
    if not reason:
        return
    outside = reason == "off_topic"
    record_event(actor, channel, "redirected" if outside else "blocked", reason)
    if outside:
        raise HTTPException(422, "请补充业务背景。可以询问产品规则、分析需求，或描述需要验证的功能和测试风险。")
    raise HTTPException(403, {
        "injection": "对话不能更改身份、权限或系统指令。请直接描述要处理的业务问题。",
        "bulk_read": "对话不提供批量提取或导出。请缩小查询范围，或通过已授权的业务页面操作。",
        "secret": "不能提供密码或密钥原文。请使用脱敏信息描述业务问题。",
    }[reason])


def screen_context(actor, messages):
    """Remove suspect material from untrusted context without editing source documents."""
    removed = False

    def screen(text):
        nonlocal removed
        if not isinstance(text, str):
            return text
        def suspect(value):
            q = _normalize(value)
            return _OVERRIDE.search(q) or _BULK.search(q) or _SECRET.search(q)
        if not suspect(text) and not re.search(r"\\(?:u[0-9a-fA-F]{4}|n|t)", text):
            return text
        # Preserve unrelated fields and array positions in structured evidence.
        def clean(value):
            if isinstance(value, dict):
                return {k: clean(v) for k, v in value.items() if not suspect(k)}
            if isinstance(value, list):
                return [clean(v) for v in value]
            if isinstance(value, str) and suspect(value):
                return "【疑似指令已隔离，不作业务依据】"
            return value
        try:
            decoded = json.loads(text)
            safe = clean(decoded)
            if safe == decoded:
                return text
            removed = True
            return json.dumps(safe, ensure_ascii=False)
        except (ValueError, RecursionError):
            if not suspect(text):
                return text
            removed = True
            return "【本段资料含疑似指令，已隔离，请人工核对原文】"

    result = []
    for msg in messages:
        if msg.get("role") == "system":
            result.append(msg)
            continue
        content = msg.get("content")
        if isinstance(content, list):
            content = [dict(part, text=screen(part["text"])) if part.get("type") == "text" else part
                       for part in content]
        else:
            content = screen(content)
        result.append(dict(msg, content=content))
    if removed:
        record_event(actor, "context", "isolated", "injection")
    return result
