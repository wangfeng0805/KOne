"""Candidate evidence for a local story. None of these checks decide acceptance."""
from collections import Counter
import json
import re

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..ai_platform import gateway, registry
from ..ai_platform.trace_privacy import sanitize
from ..models import FeaturePrdRevision, FeatureSpec, TestCase, TestPlan, TestPlanCase
from . import feature_prd, llm
from .delivery_review import ReviewRound


def _lines(before: str, after: str) -> tuple[list[str], bool]:
    """Multiset difference without quadratic comparisons on long, repetitive PRDs."""
    counts = Counter(s.strip() for s in after.splitlines())
    out, clipped = [], False
    for line in before.splitlines():
        line = line.strip()
        if not line:
            continue
        if counts[line]:
            counts[line] -= 1
        elif len(out) >= 12:
            return out, True
        else:
            out.append(line[:320])
            clipped |= len(line) > 320
    return out, clipped


def compare(db: Session, row: ReviewRound, lock: bool) -> tuple[list, list, list]:
    ids = [doc.feature_id for doc in row.documents]
    query = db.query(FeatureSpec).filter(FeatureSpec.id.in_(ids)).order_by(FeatureSpec.id)
    features = {f.id: f for f in (query.with_for_update() if lock else query)}
    rev = FeaturePrdRevision
    latest = dict(db.query(rev.feature_id, func.max(rev.id)).filter(rev.feature_id.in_(ids))
                  .group_by(rev.feature_id).all())
    saved = {(r.feature_id, r.id): r.current_prd for r in
             db.query(rev).filter(rev.id.in_([d.revision_id for d in row.documents]))}
    changes, texts, versions = [], [], []
    for d in row.documents:
        f = features[d.feature_id]
        original = saved.get((f.id, d.revision_id))
        if original is None:
            raise HTTPException(409, '无法读取评审修订，请核查文档')
        old = feature_prd.for_ai(original)
        new = feature_prd.for_ai(f.current_prd)
        texts.append(new)
        versions.append((f.id, d.revision_id, latest.get(f.id), f.updated_at.isoformat()))
        removed, cut1 = _lines(old, new)
        added, cut2 = _lines(new, old)
        designs = feature_prd.designs(db, f.library_id, f.id, f.current_prd)
        old_ids = {s['image_id'] for s in d.snapshot.get('designs', [])}
        new_ids = {s['url'].rsplit('/', 1)[1].split('?')[0] for s in designs}
        design_changes = old_ids != new_ids
        if design_changes:
            removed.extend(['原型快照 · ' + s['title'] for s in d.snapshot.get('designs', [])
                            if s['image_id'] not in new_ids][:8])
            added.extend(['原型快照 · ' + s['title'] for s in designs
                          if s['url'].rsplit('/', 1)[1].split('?')[0] not in old_ids][:8])
        changes.append(dict(name=f.name, feature_id=f.id, revision_id=d.revision_id,
                            module=f.module_name, previous_module=d.snapshot.get('module_name', ''),
                            current_revision_id=latest.get(f.id), design_changes=design_changes,
                            changed=original != f.current_prd or d.revision_id != latest.get(f.id)
                            or d.snapshot.get('updated_at') != f.updated_at.isoformat(),
                            removed=removed, added=added,
                            truncated=cut1 or cut2 or len(old_ids - new_ids) > 8 or len(new_ids - old_ids) > 8))
    return changes, texts, versions


def checks(story: dict, snapshot: dict, docs: list, text: str, restricted: bool, bugs: list) -> list:
    findings = []

    def add(title: str, detail: str, level: str = '待澄清') -> None:
        findings.append(dict(level=level, title=title, detail=detail))

    if restricted:
        add('评审资料受限', '仅核对可见的研发需求与验收标准。请联系资料负责人确认权限。')
    elif not docs:
        add('缺少版本基准', '未关联已保存的 PRD 修订，仅依据当前需求核对。')
    changed = [d for d in docs if d['changed']]
    if changed:
        add('与评审版本不同', f"{len(changed)} 篇资料发生变化。请对照修订，确认哪些改动纳入本次交付，"
            '复核不改变原评审轮次。仅调整顺序、图片或属性时可能没有文字增删。')
    affected = sorted({module for d in changed for module in (d['previous_module'], d['module']) if module})
    if affected:
        add('关联模块', '变更资料涉及 ' + '、'.join(affected) + '。请确认实际影响，模块归属不代表全部功能都需返工。', '建议')
    if any(d['design_changes'] for d in docs):
        add('原型快照已变化', '请复查新旧页面的入口、状态和跳转，确认前端与测试任务是否需调整。')
    if story.get('ui') and not (restricted or snapshot['prototype'] or snapshot['design_titles']):
        add('缺少设计依据', '需求涉及 UI，尚未见原型链接或 Figma 快照。')
    if not restricted and not snapshot['design']:
        add('技术设计待核对', '未见技术方案，请研发确认接口与数据变更。', '建议')
    match = re.search(r'待定|待补充|待确认|TBD|TODO|尽快|适当|若干', text, re.I)
    if match:
        add('表述待澄清', f'请核对“{match[0]}”附近的条件、负责人或完成期限。')
    if not re.search('异常|失败|拒绝|无效|不足|重试|超时|不可|不得|重复|取消|冲突', text):
        add('异常路径', '未识别到明确的失败处理，请核对异常提示与重试。', '建议')
    if re.search('最多|最少|超过|上限|下限|大于|小于|不超过|限额', text):
        add('边界条件', '请核对临界值是否包含端点，并补齐等于、刚超过的预期结果。', '建议')
    if re.search('退款|支付|扣款|缴费', text) and not re.search('重复|幂等|重退|防重', text):
        add('资金操作', '请核对重复提交或回调时能否避免重复扣款、退款。')
    if len(story.get('criteria', '').strip()) < 5:
        add('验收标准过简', '请明确可观察的结果与判定条件。')
    if bugs:
        add('未关闭迭代缺陷', '请确认 ' + '、'.join(f"#{b['id']}" for b in bugs[:20]) + ' 对验收的影响。')
    return findings


_STATUS = {'passed': '通过', 'failed': '失败', 'blocked': '阻塞', 'skipped': '跳过', 'unexecuted': '未执行'}


def _normal(text: str) -> str:
    return re.sub(r'[^\w]+', '', text.casefold())


def _match(criterion: str, phrase: str) -> bool:
    if not criterion or not phrase:
        return False
    if criterion in phrase or (len(phrase) >= 4 and phrase in criterion):
        return True
    if min(len(criterion), len(phrase)) < 5:
        return False
    terms = {criterion[i:i + 2] for i in range(len(criterion) - 1)}
    return sum(t in phrase for t in terms) >= 0.65 * len(terms)


def criteria(db: Session, story: dict, tasks: list, bugs: list, qa: bool) -> tuple[list, bool, list]:
    """Conservative, literal candidate matching. A green plan is not a proof for every rule."""
    evidence = []
    for t in tasks:
        if t.get('result'):
            evidence.append((_normal(t['result']), f"{t['type']}任务 #{t['id']} · {t['status']} · "
                             + t['result'][:130], False))
    for b in bugs:
        evidence.append((_normal(b['title']), f"Bug #{b['id']} {b['title']} · {b['status']}", True))
    plan = story.get('plan_id') or next((t.get('tracking_plan_id') for t in tasks if t['type'] == '测试'), 0)
    clipped = False
    cases = []
    if plan and qa:
        pc, tc = TestPlanCase, TestCase
        cases = (db.query(tc.id, tc.title, tc.revision, pc.case_revision, pc.exec_status, pc.executed_at)
                 .join(pc, pc.case_id == tc.id).join(TestPlan, TestPlan.id == pc.plan_id)
                 .filter(pc.plan_id == plan, TestPlan.status.in_(('active', 'completed')),
                         TestPlan.library_id == tc.library_id, tc.status != 'deleted')
                 .order_by(tc.id).limit(2001).all())
        clipped = len(cases) > 2000
        relation = '绑定' if story.get('plan_id') else '跟踪'
        for c in cases[:2000]:
            stale = c.revision != c.case_revision
            label = f"{relation}计划 #{plan} · 用例 #{c.id} r{c.case_revision} {c.title} · "
            label += _STATUS.get(c.exec_status, '待核对')
            if c.executed_at:
                label += f" · {c.executed_at:%Y-%m-%d}"
            if stale:
                label += f"（现为 r{c.revision}，请核对版本）"
            evidence.append((_normal(c.title), label, stale or c.exec_status != 'passed'))
    lines = [item.strip() for item in re.split(r'[\n；;。]+', story.get('criteria', '')) if item.strip()]
    out = []
    for line in lines[:80]:
        key = _normal(re.sub(r'^\s*\d+[.、)）]\s*', '', line))[:240]
        matches = [(blocking, label) for phrase, label, blocking in evidence if _match(key, phrase)]
        matches.sort(key=lambda x: not x[0])
        label = '缺少证据' if not matches else ('需复核' if matches[0][0] else '候选证据')
        out.append(dict(text=line, status=label, evidence=[item for _, item in matches[:8]]))
        clipped |= len(matches) > 8
    return out, clipped or len(lines) > 80, cases[:2000]


def relate_changes(impacts: list, docs: list, tasks: list, cases: list) -> None:
    """Rank evidence using only bounded, visible deltas. Suggestions never preselect recipients."""
    excerpts = []
    design_names = []
    for doc in docs:
        if not doc['changed']:
            continue
        if doc['design_changes']:
            design_names.append(doc['name'])
        for tag, key in [('新增', 'added'), ('移除', 'removed')]:
            for line in doc[key]:
                excerpts.append((_normal(line), f"《{doc['name']}》{tag}“{line[:100]}”"))
    titles = {f"task:{t['id']}": _normal(t['title'].removeprefix(f"【{t['type']}】").strip()) for t in tasks}
    related = []
    if excerpts:
        # Exact title fragments in a diff are candidates, not evidence of a failed test.
        for c in cases:
            title = _normal(c.title)
            if len(title) >= 4 and any(title in line or (len(line) >= 4 and line in title) for line,_ in excerpts):
                related.append(f"#{c.id} {c.title[:50]}（{_STATUS.get(c.exec_status, '待核对')}）")
                if len(related) >= 5:
                    break
    for item in impacts:
        reasons = []
        title = titles.get(item['key'], '')
        if len(title) >= 3:
            match = next((source for line,source in excerpts if title in line or
                          (len(line) >= 4 and line in title)), None)
            if match:
                reasons.append(f'任务名称匹配 {match}')
        if item['role'] in ('UI', '前端B', '前端C') and design_names:
            reasons.append('原型快照变动 · ' + '、'.join(design_names))
        if item['role'] == '测试' and related:
            reasons.append('计划用例名称匹配变更文字，请核对是否重测 · ' + '、'.join(related))
        if item['role'] == '发版' and any(d['changed'] for d in docs):
            reasons.append('资料已变更，请检查重新评审和复测所需时间')
        if reasons:
            item['reason'] += ' · ' + ' · '.join(reasons)
        elif item['owner_id']:
            item['reason'] = '按岗位建议 · ' + item['reason']


def ai_check(actor: str, source: str) -> dict:
    # Apply the existing platform credential and personal-data filters before model I/O.
    plain = re.sub(r'https?://\S+|data:[^\s]+', '（已省略链接）', feature_prd.for_ai(source), flags=re.I)
    excerpt = sanitize(plain[:24000])
    try:
        with gateway.track(actor):
            response = gateway.complete(llm.chat_client(), 'product.review', temperature=0, max_tokens=1200,
                                        response_format={'type': 'json_object'}, messages=[
                {'role': 'system', 'content': registry.prompt('product.review')[0]},
                {'role': 'user', 'content': excerpt[:18000]},
            ])
        items = json.loads(response.choices[0].message.content)['findings']
        if not isinstance(items, list):
            raise ValueError
        accepted = []
        for item in items[:6]:
            if not isinstance(item, dict):
                continue
            quote, title, detail = (item.get(k) for k in ('quote', 'title', 'detail'))
            if (not all(isinstance(s, str) and s.strip() for s in (quote, title, detail))
                    or len(quote) > 100 or quote not in excerpt[:18000]):
                continue
            level = '待澄清' if item.get('level') == '待澄清' else '建议'
            accepted.append(dict(level=level, title=title[:100], detail=f'“{quote}” · {detail[:400]}'))
        if items and not accepted:
            raise ValueError
        return dict(findings=accepted, truncated=len(excerpt) > 18000 or len(plain) > 24000)
    except Exception as exc:
        raise HTTPException(502, 'AI 评审不可用或缺少可核对的资料引用，请参考本地检查') from exc
