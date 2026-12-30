"""Only the named release owner may sign off a version, including after a handover."""
import pytest

from app.services import delivery_patrol
from test_core import client
from test_delivery import Project, member


def _ready_for_release(client, title):
    p = Project(client, title)
    p.ready()
    dev = p.task('后端')['id']
    qa = p.task('测试', p.qa)['id']
    acceptance = p.data()['tasks'][-1]['id']
    p.finish(dev)
    p.finish(qa, True)
    p.finish(acceptance)
    p.call('iteration_finish', p.it, note='验收完成')
    return p


@pytest.mark.parametrize('actor', ['admin', 'backup'])
def test_release_requires_designated_owner(client, actor, monkeypatch):
    p = _ready_for_release(client, 'owner_' + actor)
    owner, owner_headers = member('release_owner_' + actor)
    backup, backup_headers = member('release_backup_' + actor)
    p.project['roles'].update({str(owner): ['发版'], str(backup): ['发版']})
    p.call('project_update', **dict(p.project, release=owner))
    # Compare the complete state at one patrol time. A read otherwise recalculates
    # checked_at and may cross a second during the rejected request.
    checked_at = delivery_patrol.now()
    monkeypatch.setattr(delivery_patrol, 'now', lambda: checked_at)
    before = p.data()
    p.call('version_release', p.v, headers=backup_headers if actor == 'backup' else None,
           note='尝试代发', status=403)
    assert p.data() == before
    released = p.approve_release('已正式发布', headers=owner_headers)
    assert released['done_by'] == released['assignee'] == owner
    assert p.data()['requests'][0]['status'] == '已发布'


def test_reassign_only_unpublished_versions_with_history(client):
    p = _ready_for_release(client, 'release_change')
    published = p.approve_release('原发版人发布')
    drafts = [p.call('version_create', title=title, date='2027-05-12') for title in ('V2', 'V3')]
    owner, _ = member('release_replacement')
    p.project['roles'][str(owner)] = ['发版']
    p.project['roles'][str(p.me)].remove('发版')
    p.project['release'] = owner
    p.call('project_update', **p.project)
    data = p.data()
    assert data['versions'][0] == published
    assert [v['assignee'] for v in data['versions'][1:]] == [owner, owner]
    transfers = [e for e in data['events'] if e['op'] == 'project_update']
    assert [e['target_id'] for e in transfers] == [v['id'] for v in drafts]
    assert all(e['creator'] == p.me and e['assignee'] == owner
               and f"#{p.me} → #{owner}" in e['note'] for e in transfers)
    p.call('project_update', **p.project)
    assert p.data()['events'] == data['events']
