"""Measure a single HTTP precheck in a disposable SQLite project, without external services."""
from collections import Counter
import re

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.models import EnterpriseSource, FeaturePrdRevision, FeatureSpec
from app.services import enterprise
from app.services.delivery import Entry, Project
from test_delivery_bugs import engine, project
from test_delivery_review import materials, ref
from test_prd_precheck import check_editor, check_story, model, rule
from test_prd_publication import another, approve, submit


@pytest.mark.parametrize('documents', [1, 10])
def test_precheck_reads_one_story_and_one_source_list_per_stage(engine, project, materials, model, documents):
    story, _, client, auth = materials
    p = project[2]()['project']
    refs = [ref()]
    with Session(engine) as db:
        db.execute(Entry.__table__.insert(), [
            dict(project_id=p['id'], kind='logs', fields=dict(story_id=story['id'], note='模拟工时' * 100))
            for _ in range(3000)
        ])
        if documents > 1:
            refs.append(ref(2, 2))
            stamp = db.get(FeatureSpec, 1).updated_at
            for i in range(5, 5 + documents - 2):
                db.add(FeatureSpec(id=i, library_id=1, name=f'退款条件{i}', version='v1', product='商品系统',
                                   module_name='下单', updated_at=stamp, created_at=stamp, current_prd='另一个草稿'))
                db.flush()
                db.add(FeaturePrdRevision(id=i, feature_id=i, actor='admin', created_at=stamp,
                                          current_prd=f'退款申请{i}'))
                refs.append(ref(i, i))
        for i in range(100):
            rule(db, f'退款条件{i}', f'退款审批规则{i}')
        db.commit()

    queries, rows, payloads = Counter(), Counter(), Counter()

    def count_reads(conn, cursor, statement, params, context, many):
        match = re.search(r'\bFROM (\w+)', statement)
        if not match:
            return
        table = match.group(1)
        queries[table] += 1
        if 'feature_specs.current_prd' in statement or 'feature_specs.clarification_notes' in statement:
            payloads['drafts'] += 1
        if 'enterprise_passages.embedding' in statement or 'enterprise_passages.terms' in statement:
            payloads['index'] += 1

        def count_row(cursor, row):
            rows[table] += 1
            return row
        cursor.row_factory = count_row

    event.listen(engine, 'before_cursor_execute', count_reads)
    try:
        result = client.post('/api/delivery/review-precheck', headers=auth['admin'], json=dict(
            project_id=p['id'], id=story['id'], revision=p['revision'], confirmed=True, prd_revisions=refs))
    finally:
        event.remove(engine, 'before_cursor_execute', count_reads)

    assert result.status_code == 200, result.text
    assert len(model.calls) == 1 and len(model.calls[0]['documents']) == documents + 1
    assert model.calls[0]['rules'] and '另一个草稿' not in str(model.calls)
    print(f'{documents} PRD, {sum(queries.values())} SELECTs, {queries=}, {rows=}, {payloads=}')
    # Initial read, before model I/O, after model I/O. Do not share across those boundaries.
    assert rows['rd_entries'] == 3
    assert queries['enterprise_sources'] == 3 and rows['enterprise_sources'] == 300
    assert queries['feature_specs'] == 3 and not payloads['drafts']
    # Build the index once, rank each PRD, then re-read all citations for this scope twice.
    assert queries['enterprise_passages'] == documents + 3
    assert payloads['index'] == 1


@pytest.mark.parametrize('during, status', [('project_access', 403), ('revision', 409), ('criteria', 409),
                                             ('new_rule', 409), ('passage', 409)])
def test_precheck_discards_answer_after_live_change(engine, project, materials, model, during, status):
    story = materials[0]
    p = project[2]()['project']
    with Session(engine) as db:
        rule(db)
        db.commit()

    def change():
        with Session(engine) as db:
            row = db.get(Project, p['id'])
            if during == 'project_access':
                row.settings = dict(row.settings, roles={})
            elif during == 'revision':
                row.revision += 1
            elif during == 'criteria':
                entry = db.get(Entry, story['id'])
                entry.fields = dict(entry.fields, criteria='修改验收标准')
            elif during == 'passage':
                db.query(enterprise.Passage).one().text = '变化未反映在来源版本上'
            else:
                rule(db, '新增的现行规则', '未命中的新规则也应使报告失效')
            db.commit()

    model.change = change
    result = check_story(materials, project)
    assert model.calls[0]['rules']
    assert result.status_code == status and 'findings' not in result.text


def test_story_lookup_requires_project_and_kind(engine, project, materials, model):
    story = materials[0]
    with Session(engine) as db:
        original = db.query(Project).one()
        second = Project(product=original.product, title='同产品另一项目', settings=original.settings)
        db.add(second)
        db.commit()
        for options in [dict(project_id=second.id, revision=second.revision), dict(id=story['request_id'])]:
            result = check_story(materials, project, **options)
            assert result.status_code == 404 and '未找到当前工作区下的关联记录' in result.text
    assert not model.calls


def test_editor_loads_authorized_draft_only_once_per_stage(engine, materials, model):
    reads = []

    @event.listens_for(engine, 'before_cursor_execute')
    def observe(conn, cursor, statement, params, context, many):
        if 'feature_specs.current_prd' in statement:
            reads.append(statement)

    reply = check_editor(materials)
    assert reply.status_code == 200 and len(model.calls) == 1
    assert len(reads) == 3


def test_prior_release_exception_applies_only_to_its_own_prd(engine, project, materials, model):
    story = materials[0]
    post = project[1]
    submit(post, story, ref())
    approve(post, story)
    next_story = another(post)
    with Session(engine) as db:
        for feature in (1, 2):
            db.get(FeatureSpec, feature).version = 'v2'
        db.commit()
    reply = check_story(materials, project, 'admin', id=next_story['id'], prd_revisions=[ref(), ref(2, 2)])
    assert reply.status_code == 200 and reply.json()['rule_count'] == 1
    assert model.calls[0]['rules'][0]['documents'] == [1, 3]


def test_grant_race_does_not_cache_incomplete_index(engine, materials, model):
    with Session(engine) as db:
        source = rule(db)
        db.commit()
        filters = [EnterpriseSource.library_id == 1, EnterpriseSource.allow_ai.is_(True)]
        initial = enterprise.SourceSnapshot.read(db, filters)
        source.allow_ai = False
        db.commit()
        assert not enterprise.ranked_passages(db, initial, '退款', 1)
        source.allow_ai = True
        db.commit()
        assert enterprise.ranked_passages(db, filters, '退款', 1)
