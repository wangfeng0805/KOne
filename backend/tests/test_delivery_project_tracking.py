"""Project tracking is manually maintained and never a new authorization boundary."""
from datetime import datetime, timedelta, timezone

from test_core import client
from test_delivery import URL, member
from test_delivery_portfolio import _post, _workspace
from test_delivery_products import _body

from app.db import SessionLocal
from app.services.delivery import Project


def _summary(client, project, headers=None):
    rows = client.get(URL, params={'overview': True}, headers=headers or {}).json()['projects']
    return next((row for row in rows if row['id'] == project['id']), None)


def test_project_dates_status_membership_and_visibility(client):
    manager, as_manager = member('project_schedule_manager')
    tester, as_tester = member('project_schedule_tester')
    _, as_outsider = member('project_schedule_other')
    start = datetime.now(timezone(timedelta(hours=8))).date()
    earlier = (start - timedelta(days=2)).isoformat()
    data = _body(manager, title='排期示例', plan_end=earlier, products=['会员卡'])
    data['roles'][str(manager)].append('项目管理员')
    data['roles'][str(tester)] = ['测试']
    p = _post(client, data)
    assert p['project_status'] == '未开始'
    admin_view = _summary(client, p)
    assert not admin_view['participating'] and admin_view['overdue_days'] == 2
    assert admin_view['products'] == ['订单管理', '会员卡'] and 'roles' not in admin_view
    assert _summary(client, p, as_tester)['participating']
    assert _summary(client, p, as_outsider) is None
    edit = dict(data, op='project_update', project_id=p['id'], revision=p['revision'],
                project_status='进行中', plan_start=earlier, plan_end=start.isoformat())
    _post(client, edit, 403, as_tester)
    p = _post(client, edit, headers=as_manager)
    _post(client, edit, 409, as_manager)
    assert _summary(client, p, as_tester)['overdue_days'] == 0
    assert _workspace(client, p, as_tester)['project']['project_status'] == '进行中'
    for status, days in [('已挂起', 2), ('已关闭', 0)]:
        p = _post(client, dict(edit, revision=p['revision'], project_status=status, plan_end=earlier),
                  headers=as_manager)
        assert _summary(client, p)['overdue_days'] == days
    # Older editors shouldn't erase schedule, status or secondary product links.
    older = _body(manager, title=p['title'], op='project_update', project_id=p['id'],
                  revision=p['revision'], roles=p['roles'])
    saved = _post(client, older)
    for key in ('project_status', 'plan_start', 'plan_end', 'products'):
        assert saved[key] == p[key]
    cleared = _post(client, dict(older, revision=saved['revision'], plan_start='', plan_end=''))
    assert cleared['plan_start'] == cleared['plan_end'] == ''


def test_project_tracking_validation_and_legacy_unknown(client):
    me = client.get(URL).json()['me']
    data = _body(me, title='状态日期边界')
    for invalid in [dict(project_status='执行中'), dict(project_status=False), dict(project_status=''),
                    dict(plan_start='2027-02-29'), dict(plan_end=None),
                    dict(plan_start='2027-12-12', plan_end='2027-12-11')]:
        _post(client, {**data, **invalid}, 422)
    p = _post(client, dict(data, plan_start='2028-02-29'))
    _post(client, dict(data, op='project_update', revision=p['revision'],
                       project_id=p['id'], plan_end='2027-11-01'), 422)
    assert _summary(client, p)['plan_start'] == '2028-02-29'
    with SessionLocal() as db:
        old = Project(title='历史项目', product=data['product'],
                      settings={key: data[key] for key in ('roles', 'modules', 'pm', 'lead', 'release')})
        db.add(old)
        db.flush()
        pid = old.id
        db.commit()
    legacy = _summary(client, {'id': pid})
    assert not legacy['project_status'] and not legacy['overdue_days']
    updated = _post(client, dict(data, title='历史项目', op='project_update', project_id=pid,
                                 revision=legacy['revision'], plan_end='2020-01-01'))
    assert not updated.get('project_status') and not _summary(client, updated)['overdue_days']
    product = _post(client, dict(op='product_create', product='示例排期工具', pm=me, lead=me,
                                 project_status='已关闭', plan_start='2027-12-12'))
    for row in (product, _summary(client, product)):
        assert 'project_status' not in row and 'plan_start' not in row
