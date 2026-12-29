"""Group questions for a human. Similar wording never authorizes a decision."""
from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import json
import re

from fastapi import HTTPException

from ..domain.cards import card_of, mark_refinement_edits
from . import decision_scope, matrix, point_evaluation
from .audit import record


_TOPICS = (
    ('同车牌多账号支付', r'车牌', r'多账号|多账户|同时唤起|多人', r'支付|缴费'),
    ('锁车与放行', r'锁车|LockStatus', r'出场|放行|缴费'),
    ('停车计费金额', r'查费|停车费', r'总额|已付|待付'),
    ('退款手续费', r'退票|退款', r'手续费'),
    ('退款到账时限', r'退款|退票', r'到账', r'期限|时限|分钟|小时|工作日|多久'),
    ('支付防重', r'支付|扣款', r'重复|幂等|并发'),
    ('锁座释放', r'锁座|座位', r'释放|到期|超时'),
    ('优惠叠加', r'优惠券|折扣|促销', r'叠加|互斥|同享'),
)


def current(job):
    card = card_of(job, 'coverage')
    if (job.status != 'coverage' or not card or card.get('_submitted') or not card.get('revision')
            or card.get('cursor', 0) < card.get('total_parts', 0)
            or (card.get('analysis') or {}).get('status') in ('running', 'pausing', 'paused', 'failed')):
        raise HTTPException(409, '请在资料分析完成后，打开当前可编辑的矩阵')
    return card


def _bucket(row):
    text = row['point']
    origin = row.get('source', '')
    if (row.get('dimension') in ('资料缺失', '范围确认') or origin.startswith('Figma《')
            or '快照' in row.get('reason','')):
        return
    source = origin.split(' · ')[0].strip()
    note = row.get('refinement') or {}
    if note.get('stale') or note.get('decision') in ('合并', '已排除', '仅参考', '范围外'):
        return
    context = ' '.join([text, origin, *(row.get(k) or '' for k in
                                      ('business_object','precondition','operation','expected'))])
    vendors = point_evaluation._vendors(context)
    environments = {name for name, expr in [('生产',r'(?<!非)生产环境|(?<![a-z])prod(?:uction)?(?![a-z])'),
        ('UAT',r'验收环境|(?<![a-z])uat(?![a-z])'),('测试',r'测试环境|非生产环境|(?<![a-z])sit(?![a-z])'),('预发',r'预发布?环境|staging')]
                    if re.search(expr,context,re.I)}
    if len(environments)>1:
        return
    if note.get('system') not in (None,'','通用','跨系统通用'):
        vendors.add(note['system'])
    if len(vendors) > 1 or note.get('system') == '跨系统通用':
        return
    scope = next(iter(vendors), source or '本轮需求')
    if environments:
        scope += ' · ' + next(iter(environments))
    obj = (row.get('business_object') or '').strip()
    hits = [label for label, *patterns in _TOPICS if all(re.search(p,text,re.I) for p in patterns)]
    if len(hits) > 1:
        return
    topic = hits[0] if hits else (obj or row.get('rule_id') or text)
    return scope, topic


def suggestions(db, job, card):
    pending = set(card.get('pending_ids', []))
    ignored = decision_scope.terms(job.state.get('confirmed') or {})
    groups = defaultdict(list)
    for row in matrix.display(db, job, card)['items']:
        if (row.get('selected') or row.get('exclusion') or row.get('clarification') or row.get('confirm_new')
                or row.get('stale_evidence') or row.get('stale_case') or row.get('conflicts')
                or row.get('regression') or row.get('auto_rule_id') or row.get('evidence_ids')
                or '原图' in row.get('reason','') or decision_scope.excluded(row['point'], ignored)):
            continue
        if not (row['id'] in pending or row.get('unclear') or row.get('action') == '待确认'):
            continue
        bucket = _bucket(row)
        if bucket:
            groups[bucket].append(row['id'])
    result = []
    for (scope, topic), ids in groups.items():
        if len(ids) > 1:
            payload = json.dumps([job.id,card['revision'],scope,topic,ids])
            result.append(dict(scope=scope, topic=topic, ids=ids, key=sha256(payload.encode()).hexdigest()))
    return result


def apply(db, job, body):
    card = current(job)
    chosen = set(body.ids)
    if not body.answer.strip() or len(chosen) != len(body.ids):
        raise HTTPException(422, '请填写共同依据，并检查重复编号')
    if card['revision'] != body.revision:
        raise HTTPException(409, '矩阵已变化，请重新打开任务')
    group = next((g for g in suggestions(db,job,card) if g['key']==body.key), None)
    if not group or not chosen.issubset(group['ids']):
        raise HTTPException(409, '适用范围或引用已变化，请重新核对同组测试点')
    before = [row for row in card['items'] if row['id'] in chosen]
    # Rematch only the selected subset. Other rows may have individual choices.
    after = matrix.review(db, job, dict(items=before, revision=body.revision),
                          [dict(p, clarification=body.answer) for p in before], body.revision,
                          refresh=True, changed_only=True)
    updates = {p['id']:p for p in after}
    rows = [updates.get(p['id'],p) for p in card['items']]
    if card.get('refinement'):
        mark_refinement_edits(card,rows)
    card.update(items=rows, revision=body.revision + 1)
    card['pending_ids'] = [i for i in card.get('pending_ids',[]) if i not in chosen]
    card.setdefault('group_history',[]).append(dict(ids=list(updates), actor=job.owner, topic=group['topic'],
        scope=group['scope'], revision=card['revision'], at=datetime.now(timezone.utc).isoformat()))
    record(db,job.owner,'归并澄清',job.id,f"{len(chosen)} 项 · 矩阵修订 {card['revision']}")
    return card
