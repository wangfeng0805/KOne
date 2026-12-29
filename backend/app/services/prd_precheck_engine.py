"""Advisory checks only. The caller checks live access before and after analysis."""
import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..ai_platform import gateway, registry
from ..ai_platform.trace_privacy import sanitize
from . import feature_prd, llm
from .llm import scene_client


_LIMIT = 18000
_LINK = re.compile(r'(?:[a-z][a-z0-9+.-]{1,24}://|data:|mailto:|javascript:|www\.|/api/|//)\S+'
                   r'|(?<=\]\()[^)\r\n]+', re.I)
_MASKED = re.compile(r'（已省略链接）|\[已脱敏\]|【配图未提供说明】')
_DESIGN_TOKEN = re.compile(r'figd_[a-zA-Z0-9_-]{12,}')


class _Finding(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid', str_strip_whitespace=True)
    category: Literal['规则冲突', '需求漏项', '异常边界']
    level: Literal['高', '中', '低']
    title: str = Field(min_length=1, max_length=100)
    detail: str = Field(min_length=1, max_length=400)
    suggestion: str = Field(min_length=1, max_length=400)
    document: int = Field(ge=1)
    quote: str = Field(min_length=2, max_length=100)
    rule: int | None = Field(default=None, ge=1)
    rule_quote: str | None = Field(default=None, min_length=2, max_length=100)


class _Result(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    findings: list[_Finding] = Field(max_length=6)


def _plain(text: str) -> str:
    plain = _LINK.sub('（已省略链接）', feature_prd.for_ai(text[:24000])).strip()
    return _DESIGN_TOKEN.sub('[已脱敏]', plain)


def search_excerpt(text: str, limit: int) -> str:
    """Avoid spending the entire local retrieval query on template headers."""
    text = sanitize(_plain(text))
    if len(text) <= limit:
        return text
    size = (limit - 2) // 3
    middle = (len(text) - size) // 2
    return ' '.join((text[:size], text[middle:middle + size], text[-size:]))


def _usable(text: str) -> bool:
    return bool(re.search(r'\w', _MASKED.sub('', text)))


def _project(documents: list[dict], rules: list[dict], warnings: list[str]) -> tuple[dict, list[dict]]:
    # Redact the fields in one snapshot so a credential in one document is masked
    # even if another document, heading or citation echoes it without its label.
    fields = [dict(name=_plain(d['name']), text=_plain(d['text'])) for d in documents]
    fields.extend({k: _plain(r[k]) for k in ('title', 'text', 'location', 'version')} for r in rules)
    safe = sanitize(fields, limit=262144 * max(1, len(fields)))
    docs = [dict(index=i, name=d['name'][:160], text=d['text'])
            for i, d in enumerate(safe[:len(documents)], 1)]
    refs, sources = [], []
    for source, row in zip(rules, safe[len(documents):]):
        if not _usable(row['text']):
            continue
        ref = dict(index=len(refs) + 1, title=row['title'][:160], text=row['text'])
        if 'documents' in source:
            scope = source['documents']
            if not isinstance(scope, list):
                continue
            allowed = {n for n in scope if type(n) is int}
            ref['documents'] = [d['index'] for d in docs if d['index'] in allowed]
            if not ref['documents']:
                continue
        refs.append(ref)
        sources.append(dict(id=source['id'], text=source['text'], revision=source['revision'],
                            location=row['location'], version=row['version']))
    payload = dict(documents=docs, rules=refs)
    clipped = _excerpt(payload)
    if (clipped or any(len(d['text']) > 24000 or len(d['name']) > 160 for d in documents)
            or any(len(r['text']) > 24000 or len(r['title']) > 160 for r in rules)):
        warnings.append('材料或规则较长，预检内容已截断，请人工核对未覆盖的部分。')
    return payload, sources


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _excerpt(payload: dict) -> bool:
    """Share one JSON budget, giving space left by shorter excerpts to longer ones."""
    entries = payload['documents'] + payload['rules']
    texts = [item['text'] for item in entries]
    for item in entries:
        item['text'] = ''
    remaining = _LIMIT - len(_json(payload))
    truncated = False
    # Count JSON escapes as well as the original characters. Keep each excerpt contiguous.
    for n, (item, text) in enumerate(sorted(zip(entries, texts), key=lambda pair: len(_json(pair[1])))):
        share = max(0, remaining // (len(entries) - n))
        end = min(len(text), share)
        while (cost := len(_json(text[:end])) - 2) > share:
            end = end * share // cost
        item['text'] = text[:end]
        remaining -= cost
        truncated |= end < len(text)
    return truncated


def _object(pairs: list[tuple]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('重复字段')
    return result


def _check_quote(quote: str, sent: dict, source: dict) -> None:
    if (_MASKED.search(quote) or not re.search(r'\w.*\w', quote, re.S)
            or quote not in sent['text'] or quote not in source['text']):
        raise ValueError('引文无法核实')


def _verified(content: str, payload: dict, documents: list[dict], rules: list[dict]) -> list[dict]:
    result = _Result.model_validate(json.loads(content, object_pairs_hook=_object))
    findings = []
    for item in result.findings:
        doc = payload['documents'][item.document - 1]
        _check_quote(item.quote, doc, documents[item.document - 1])
        if any(sanitize(_plain(s)) != s for s in (item.title, item.detail, item.suggestion)):
            raise ValueError('建议含有链接或敏感内容')
        # 冲突必须能在送审材料和适用规则中分别定位原文。模型只提供序号和引文，
        # 来源标题、位置和版本由服务端从本次已核验的规则中补齐。
        ref = None
        if item.rule or item.rule_quote or item.category == '规则冲突':
            if not item.rule or not item.rule_quote:
                raise ValueError('缺少规则依据')
            index = item.rule - 1
            rule = rules[index]
            sent = payload['rules'][index]
            if 'documents' in sent and item.document not in sent['documents']:
                raise ValueError('规则不适用于该材料')
            _check_quote(item.rule_quote, sent, rule)
            if item.category == '规则冲突' and item.quote == item.rule_quote:
                raise ValueError('冲突引文相同')
            ref = dict(title=sent['title'], location=rule['location'],
                       revision=rule['revision'], version=rule['version'], quote=item.rule_quote)
        findings.append(dict(item.model_dump(exclude={'rule_quote'}), document=doc['name'], rule=ref))
    return findings


def _local(docs: list[dict], originals: list[dict]) -> list[dict]:
    """Questions tied to concrete phrases. Never infer policy conflicts locally."""
    results = []
    combined = '\n'.join(d['text'] for d in docs)

    def suggest(pattern: str, category: str, title: str, detail: str, suggestion: str) -> None:
        for doc in docs:
            for line in _MASKED.sub('\n', doc['text']).splitlines():
                match = re.search(pattern, line, re.I)
                if match:
                    start = max(0, match.start() - 32)
                    quote = line[start:start + 90].strip()
                    if quote not in originals[doc['index'] - 1]['text']:
                        continue
                    results.append(dict(category=category, level='中', title=title, detail=detail,
                                        suggestion=suggestion, document=doc['name'], rule=None,
                                        quote=quote))
                    return

    suggest('待定|待补充|待确认|TBD|TODO|尽快|适当|若干', '需求漏项', '条件待明确',
            '这处描述能否直接用于验收？', '明确适用对象、触发条件和可观察的预期结果，替换待定表述。')
    if not re.search('重复|幂等|防重|重退', combined):
        suggest('退款|支付|扣款|缴费', '异常边界', '重复资金操作',
                '用户重复提交或支付渠道重复回调时会怎样？', '明确同一笔交易只处理一次，并补充重复请求的返回结果。')
    suggest(r'最多|最少|超过|上限|下限|大于|小于|限额|\d+\s*(?:天|次|元|小时)', '异常边界', '临界值处理',
            '达到限制和刚超出限制时分别如何处理？', '注明是否包含端点，并为等于和超过限制各写一条验收样例。')
    if not results:
        suggest(r'\w', '需求漏项', '核对验收条件', '这项要求如何验证？',
                '为该场景列出操作角色、前置条件、操作步骤和成功后的可观察结果。')
        if not re.search('异常|失败|拒绝|重试|超时|重复|取消', combined):
            suggest(r'\w', '异常边界', '核对异常处理', '操作中断后用户如何继续？',
                    '补充失败提示、数据保留范围和可重试条件。')
    return results


def analyze(actor: str, documents: list[dict], rules: list[dict]) -> dict:
    warnings = []
    payload, rules = _project(documents, rules, warnings)
    if not rules:
        warnings.append('未匹配到已授权的现行规则，未比对规则冲突，仅检查需求漏项和异常边界。')
    docs = [d for d in payload['documents'] if _usable(d['text'])]
    if not docs:
        warnings.append('缺少可核对的材料正文，AI 预检未完成。')
        return dict(mode='local', findings=[], warnings=warnings, rule_count=len(rules))

    try:
        client = scene_client(llm.chat_client(), "product.review")
        if client is None:
            raise ValueError('未配置模型')
        with gateway.track(actor):
            response = gateway.complete(
                client, 'product.review', prompt_variant='precheck', citations=[r['id'] for r in rules],
                temperature=0, max_tokens=1800, response_format={'type': 'json_object'},
                messages=[{'role': 'system', 'content': registry.prompt('product.review.precheck')[0]},
                          {'role': 'user', 'content': _json(payload)}])
        choice = response.choices[0]
        if (getattr(choice, 'finish_reason', None) not in (None, 'stop')
                or getattr(choice.message, 'refusal', None) or getattr(choice.message, 'tool_calls', None)):
            raise ValueError('模型结果不完整')
        findings = _verified(choice.message.content, payload, documents, rules)
    except Exception:
        # Never return provider errors, model prose or a partial result that looks complete.
        warnings.append('AI 预检未完成，模型不可用或引文无法核实。以下仅为本地提示，请人工核对现行规则。')
        return dict(mode='local', findings=_local(docs, documents), warnings=warnings, rule_count=len(rules))
    return dict(mode='ai', findings=findings, warnings=warnings, rule_count=len(rules))
