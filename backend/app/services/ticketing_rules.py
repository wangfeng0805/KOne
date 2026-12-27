"""票务审核共用的本地规则。只识别原测试点已有的动作，不从需求标题推断步骤。"""
import re
import unicodedata
from dataclasses import dataclass


# 同一组动作同时用于场景命名和流程排序。一个点若同时命中多步，不替它选择其中一步。
_ROUTES = {
    "选座票务": (
        ("查询座位图", r"(?:查询|打开|加载|查看|获取|展示)(?:场次)?座位图|座位图(?:加载|查询|返回)"),
        ("选择座位", r"选择(?:可售|可选)?座位|选中(?:可售)?座位|选座成功|^选座$"),
        ("锁座", r"锁定(?:所选)?座位|提交锁座|发起锁座|锁座(?:成功|请求|后|返回)|^锁座$"),
        ("提交购票订单", r"(?:创建|提交)(?:购票|选座|门票)订单|(?:选座|购票)下单"),
        ("支付票款", r"(?:选座|购票|门票)订单支付成功|支付票款成功"),
        ("出票", r"(?:购票|门票|选座).*出票成功"),
    ),
    "退票": (
        ("核对退票档位", r"(?:匹配|核对|确定|查询)(?:阶梯)?退票(?:档位|阶梯|时段)|退票匹配档位"),
        ("试算退票费用", r"(?:退票.*(?:试算|预估)|(?:试算|预估).*退票)|(?:计算|核算)退票手续费"),
        ("提交退票申请", r"(?:提交|发起)(?:阶梯)?退票|申请退票|退票申请提交"),
        ("核对退票结果", r"退票(?:成功|完成|结果|到账)|查询退票状态"),
    ),
}
_SEAT = r"选座|锁座|抢座|座位图|(?:选择|选中|锁定)(?:所选|可售|可选)?座位|购票|门票(?:订单|出票)|支付票款"
_TICKET = re.compile(_SEAT + r"|退票")
_OTHER = re.compile(r"停车|车位|车场|车牌|航班|机票|火车票|餐位|工位|会议室|发票|报表|统计表")
_FAILURE = re.compile(
    r"异常|失败|并发|幂等|冲突|抢座|超卖|重复|多人|同时|已售|已锁|已被占用|库存不足|"
    r"拒绝|拦截|驳回|售罄|不可|不能|不允许|不得|禁止|不一致|不符|越权|回滚|重试|无效|错误|不足以|未授权")
_BOUNDARY = re.compile(
    r"边界|临界|上限|下限|阈值|大于|小于|[<>≤≥]|恰好|刚好|等于|超过|不足|到期|过期|超时|截止|逾期|开[场演][前后]|"
    r"\d+(?:\.\d+)?(?:秒|分钟|小时|天|日|[hH])|(?:手续费|金额|费率)(?:为|等于)?(?:零|0(?![\d.]))|免手续费")
_CRITICAL = re.compile(r"手续费|费率|应退|实退|退款金额|重复退款|重复退票|并发|抢座|超卖|同时.*(?:座位|锁座)")
# 绑定金额与字段名，避免将「应退90元、手续费10元」与「手续费90元、应退10元」视为相同条件。
_VARIANTS = re.compile(
    r"场次[0-9A-Za-z_-]+|[A-Za-z]区|全额|部分|线上|线下|小程序|售票窗口|微信|支付宝|"
    r"第?[一二三四五六七八九十]+档|(?:(?:手续费|费率|应退金额|实退金额|退款金额|应退|实退)(?:为|[:=])?)?"
    r"[+-]?\d+(?:\.\d+)?(?:元|分|%|张|座|排|号|场|档)?")
# 「无需锁座」「未申请退票」可能是正常业务条件，也不能当成已执行的正向动作。
_SIDE = re.compile(r"未|不|无需|无须|免|跳过|禁止|取消|撤销|解除|释放|图例|配色|排版|文案|接口说明|开关|模板")

# 变更影响只对明确的外围展示建议暂缓。资金、状态等依赖在外围项中仍优先保留。
BRANCHES = (
    ("座位图图例", r"座位图的?(?:图例配色|图例样式)", r"图例|配色|座位图样式"),
    ("退票说明排版", r"退票说明的?(?:排版|字体|字号)", r"退票说明|排版|字体|字号"),
)
DOMAINS = (("选座锁座", _SEAT),)
DEPENDENCIES = (("票务交易", r"锁座|座位状态|可售座位|退票申请|手续费|应退|实退|费率|开场前|开演前"),)


@dataclass(frozen=True)
class Check:
    stage: tuple[str, int, str] | None
    risk: str
    critical: bool
    standalone: bool
    variants: tuple[str, ...]


def in_scope(text: str) -> bool:
    return bool(_TICKET.search(text)) and not _OTHER.search(text)


def _normalize(text: str) -> str:
    # 保留字段间的换行。场次分隔符和数值与单位间的空格不改变条件。
    text = re.sub(r"[^\S\n]+", "", unicodedata.normalize("NFKC", text))
    return re.sub(r"场次[:=]", "场次", text)


def inspect(row: dict) -> Check | None:
    """业务对象和动作可证明步骤。预期、前置及澄清只用来限制合并并识别风险。"""
    # 「阶梯退票」和「试算手续费」可能分列在对象和操作里，二者合读仍不能跨测试点。
    obj = row.get("business_object") or ""
    operation = row.get("operation") or ""
    action = _normalize("\n".join((row["point"], operation, obj + operation)))
    if not in_scope(action):
        return None
    detail = "\n".join(row.get(key) or "" for key in ("dimension", "precondition", "expected", "clarification"))
    text = action + "\n" + _normalize(detail)
    risk = "异常" if _FAILURE.search(text) else "边界" if _BOUNDARY.search(text) else ""
    stages = [(route, i, label) for route, steps in _ROUTES.items()
              for i, (label, pattern) in enumerate(steps) if re.search(pattern, action, re.M)]
    standalone = bool(risk or len(stages) > 1 or _SIDE.search(text))
    return Check(stage=stages[0] if stages and not standalone else None, risk=risk,
                 critical=bool(_CRITICAL.search(text)), standalone=standalone,
                 variants=tuple(dict.fromkeys(_VARIANTS.findall(text))))
