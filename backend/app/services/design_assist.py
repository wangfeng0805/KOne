"""Local test-design references. Replace retrieve() when approved providers are available."""

LABELS = {"code": "公司代码", "knowledge": "公司知识库"}

# Each topic pairs a sample implementation path with a business review checklist.
_SAMPLES = [
    (("退款", "退票", "退卡", "退费"), "退款",
     "状态变更示例", "校验可退状态 → 计算退款金额 → 更新订单。检查重复提交和退款回调失败时的状态。",
     "售后核对清单", "核对部分退款、优惠分摊和剩余权益。金额口径与权益保留条件需由需求确认。"),
    (("停车", "车牌", "车场", "道闸"), "停车",
     "出入场接口示例", "识别车牌 → 匹配入场记录 → 接收离场通知。检查通知重复、超时和乱序。",
     "车场对接清单", "核对跨车场车牌匹配、无入场记录和人工放行场景，确认异常处理口径。"),
    (("上传", "文件格式", "文件大小", "扩展名"), "文件上传",
     "文件处理示例", "校验文件 → 写入存储 → 关联业务记录。检查中断重试和关联失败后的残留文件。",
     "上传验收清单", "核对允许的格式、大小边界、预览与访问范围，未给出限制时先提问。"),
    (("次卡", "转赠", "核销", "储值卡", "会员卡"), "会员卡",
     "权益变更示例", "核对持有人 → 校验有效状态 → 更新权益。检查并发核销和变更失败后的回滚。",
     "权益流转清单", "对照原持有人和接收人的可用权益，确认过期、冻结和重复操作的处理方式。"),
    (("积分", "到期提醒"), "积分",
     "积分明细示例", "读取可用批次 → 更新明细 → 重算余额。检查到期与消费同时发生时的数据一致性。",
     "积分核对清单", "核对有效期边界、不同批次及已用积分的处理方式。"),
    (("报表", "导出", "筛选"), "数据报表",
     "报表查询示例", "解析筛选条件 → 应用数据权限 → 分页查询。对照导出结果与页面范围。",
     "报表验收清单", "核对统计口径、时间边界、空结果及不同角色可见范围。"),
    ((), "通用",
     "业务操作示例", "校验输入 → 判断当前状态 → 执行操作 → 返回结果。检查失败分支与重复请求。",
     "业务验收清单", "核对适用角色、操作前提、成功结果和失败后的可恢复状态。"),
]


def retrieve(sources, title, message, files):
    """Return only fixture data. No repository, knowledge service or network access."""
    if not sources:
        return []
    # A generic filename such as 附件.txt should not make this a file-upload feature.
    texts = [title, message, *(f.filename for f in files)]
    texts.extend((f.extracted_text or f.caption or "")[:6000] for f in files)
    sample = next((row for text in texts for row in _SAMPLES if any(k in text for k in row[0])), _SAMPLES[-1])
    _, topic, code_title, code, knowledge_title, knowledge = sample
    pairs = {"code": (code_title, code), "knowledge": (knowledge_title, knowledge)}
    return [dict(source=key, label=LABELS[key], mock=True, title=f"{topic} · {pairs[key][0]}",
                 summary=pairs[key][1]) for key in sources]


def guidance(references):
    if not references:
        return ""
    lines = ["【辅助设计 · 模拟资料】仅用于提示测试角度，不可作为业务事实、原文引用或预期结果。",
             "仅在需求和已确认范围内使用。缺少依据时提问，不虚构规则或扩大测试范围。"]
    lines.extend(f"- {r['label']}（模拟）· {r['title']}：{r['summary']}" for r in references)
    return "\n".join(lines)
