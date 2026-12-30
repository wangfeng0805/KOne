"""Reports are private to the signed-in account, even for administrators."""
from datetime import timedelta
from test_core import add_tester, client
from app.db import SessionLocal
from app.models import GenerationJob, Operation, User
from app.services.auth import create_token
from app.ai_platform.records import Profile

URL = '/api/platform/work-report'


def test_assigned_case_reviews_are_live_private_and_separate_from_drafts(client, monkeypatch):
    from app.ai_platform import work_report as wr
    from app.db import engine, get_db
    from app.models import CaseReview, CaseReviewComment, CaseReviewItem, Library, TestCase

    # Keep the seeded reviews out of other modules that also sign in as admin.
    with engine.connect() as conn:
        conn.begin()
        with SessionLocal(bind=conn) as db:
            monkeypatch.setitem(client.app.dependency_overrides, get_db, lambda: db)
            before = client.get(URL).json()['kasiqa']['reviews']
            peer = User(username='admin_peer', display_name='管理员', password_hash='unused')
            add_tester(db, peer)
            auth = {'Authorization': 'Bearer ' + create_token(peer)}
            other = Library(name='评审隔离库')
            db.add(other)
            db.flush()
            old = wr.now().replace(tzinfo=None) - timedelta(days=4)

            def review(title, status='open', reviewers=('admin',), library_id=1):
                row = CaseReview(library_id=library_id, title=title, description='private-body',
                                 reviewers=list(reviewers), created_by='admin', status=status,
                                 created_at=old, updated_at=old)
                db.add(row)
                db.flush()
                return row

            first = review('评审甲', 'in_progress', [peer.username, 'admin'])
            second = review('评审乙')
            foreign = review('同名评审人', reviewers=[peer.username])
            elsewhere = review('另一个库', library_id=other.id)
            review('已完成', 'completed')
            review('已关闭', 'closed')
            for row, status in [(first, 'modified'), (second, 'pending')]:
                case = TestCase(library_id=1, title='private-case')
                db.add(case)
                db.flush()
                item = CaseReviewItem(review_id=row.id, case_id=case.id, review_status=status)
                db.add(item)
                db.flush()
                db.add(CaseReviewComment(review_id=row.id, item_id=item.id, case_id=case.id,
                                         content='private-comment', author='admin', resolution='fixed'))
            db.commit()
            report = client.get(URL + '?reviewer=admin_peer').json()
            cards = report['case_reviews']
            assert [r['id'] for r in cards if r['id'] >= first.id] == [second.id, first.id]
            assert report['kasiqa']['reviews'] == before
            assert 'private-' not in str(cards)
            by_id = {r['id']: r for r in cards}
            assert by_id[second.id]['counts']['pending'] == 1
            assert by_id[first.id]['counts']['modified'] == by_id[first.id]['counts']['open_comments'] == 1
            assert set(by_id[first.id]) == {'id', 'title', 'library_id', 'status', 'status_label', 'counts'}
            assert [r['id'] for r in client.get(URL, headers=auth).json()['case_reviews']] == [foreign.id, first.id]
            assert [r['id'] for r in client.get(URL, params={'library_id': other.id}).json()['case_reviews']] == [elsewhere.id]
            assert client.get(URL + '?library_id=0').status_code == 422
            first.reviewers = [peer.username]
            second.status = 'completed'
            db.get(Profile, peer.id).jobs = ['PM']
            db.commit()
            assert all(r['id'] < first.id for r in client.get(URL).json()['case_reviews'])
            assert 'case_reviews' not in client.get(URL, headers=auth).json()


def test_my_pending_and_today(client, monkeypatch):
    from app.ai_platform import work_report as wr
    from app.services import matrix
    with SessionLocal() as db:
        user = User(username='report_user', password_hash='unused')
        db.add(user)
        db.flush()
        db.add(Profile(user_id=user.id, jobs=['QA', 'DEV']))
        headers = {'Authorization': 'Bearer ' + create_token(user)}
        def job(key, status, card):
            return GenerationJob(id=key, owner=user.username, title=key, status=status,
                                 state={'library_id': 1, 'messages': [{'cards': [card]}]})
        row = job('review-only', 'partial', dict(type='case_drafts', items=[
            {'draft_id':'a'}, {'draft_id':'b', 'accepted_case_id':42}, {'draft_id':'c','discarded':True}]))
        row.updated_at = wr.now().replace(tzinfo=None) - timedelta(days=2)
        db.add(row)
        db.add(job('scope-only', 'coverage', dict(type='coverage', items=[
            dict(id='T01', point='收取手续费', unclear=True, suggestions=['ref']),
            dict(id='T02', point='收取手续费', unclear=True, exclusion='跳过'),
            dict(id='T03', point='收取手续费', unclear=True, clarification='已核对')])))
        db.add(job('decision-only', 'decision', dict(type='decision_card', questions=[
            {'id':'q'}, {'id':'skip'}], _ignoredQuestionIds=['skip'])))
        for _ in range(2):
            db.add(Operation(actor=user.username, action='提交需求分析', target='scope-only', detail=''))
        db.add(Operation(actor=user.username, action='提交需求分析', target='review-only', detail='',
                         created_at=wr.now().replace(tzinfo=None)-timedelta(days=3)))
        db.add(Operation(actor=user.username, action='提交需求分析', target='review-only', detail=''))
        db.commit()
    monkeypatch.setattr(matrix,'evidence',lambda *a,**kw: {'ref':{'id':'ref','text':'免收手续费'}})
    result = client.get(URL, headers=headers).json()
    assert 'product' not in result and 'development' not in result
    qa = result['kasiqa']
    assert qa['analyses']==1 and qa['generated']==0
    assert (qa['reviews'],qa['clarifications'],qa['conflicts']) == (1,2,1)
    assert {j['id'] for j in qa['tasks']} == {'review-only','scope-only','decision-only'}
    assert 'review-only' not in client.get(URL+'?owner=report_user').text
    assert '免收手续费' not in str(result)
    with SessionLocal() as db:
        db.get(Profile,user.id).jobs = ['DEV']
        db.commit()
    assert 'kasiqa' not in client.get(URL, headers=headers).json()


def test_product_scope(client, monkeypatch):
    from app.ai_platform import product
    with SessionLocal() as db:
        u = User(username='report_pm',password_hash='unused')
        db.add(u)
        db.flush()
        db.add(Profile(user_id=u.id,jobs=['PM']))
        db.commit()
        headers = {'Authorization':'Bearer '+create_token(u)}
    for mode in ('model','extract','empty'):
        monkeypatch.setattr(product,'ask',lambda *args,**kw:dict(mode=mode,answer='response',sources=[]))
        assert client.post('/api/platform/product',headers=headers,json={'question':'退款规则'}).is_success
    report=client.get(URL,headers=headers).json()
    assert 'kasiqa' not in report
    assert report['product']==dict(model=1,extract=1,empty=1)


def test_generation_report(client,monkeypatch):
    from test_jobs import story_turn,turn
    from app.agent import loop
    from app.services import jobs
    before=client.get(URL).json()['kasiqa']
    jid,_=story_turn(client,message='测试场次展示')
    monkeypatch.setattr(jobs,'build_coverage',lambda *args,**kwargs: [
        dict(id='T01',point='核对场次',dimension='功能',action='新增',selected=True)])
    _,cards=turn(client,job_id=jid,card_action={'type':'confirm_generation'})
    def generate(*a,**kw):
        yield dict(type='card',card=dict(type='case_drafts',items=[
            dict(title='检查场次',steps=[dict(step='查询',expected='显示场次')],point_ids=['T01'])]))
    monkeypatch.setattr(loop,'run_chat',generate)
    turn(client,job_id=jid,card_action={'type':'confirm_coverage','items':cards[0]['items']})
    qa=client.get(URL).json()['kasiqa']
    for key in ['generated','analyses','reviews']:
        assert qa[key]==before[key]+1
    assert qa['reused']==before['reused']


def test_pending_intake_retry_and_reuse(client, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from app.ai_platform import work_report as wr
    from app.services import jobs
    clock = datetime(2026, 12, 20, 23, 59, tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(wr, 'now', lambda: clock)
    with SessionLocal() as db:
        u = User(username='report_qa',password_hash='unused')
        add_tester(db, u)
        db.flush()
        headers = {'Authorization':'Bearer '+create_token(u)}
        for status in ('tasks','failed','completed','generating'):
            jobs.create(db,u.username,status,status,[])
        job=jobs.create(db,u.username,'复用场次','generating',[])
        job.state.update(confirmed={},stage='confirm_coverage')
        jobs.append(job,'', [dict(type='coverage',items=[
            dict(id='T1',selected=True,action='复用',case_ids=[11,12]),
            dict(id='T2',selected=True,action='复用',case_ids=[11]),
            dict(id='T3',selected=False,action='复用',case_ids=[22])])])
        jobs.execute(db,job,lambda _:None)
    result=client.get(URL,headers=headers).json()['kasiqa']
    assert result['reused']==2
    assert {task['status'] for task in result['tasks']} == {'tasks','failed'}
    clock += timedelta(minutes=1)
    result=client.get(URL,headers=headers).json()['kasiqa']
    assert result['reused']==0 and len(result['tasks'])==2


def test_planned_employees_cannot_receive_work(client,monkeypatch):
    from app.ai_platform import registry
    from app.services.delivery import Entry, Project
    monkeypatch.setattr(registry,'visible',lambda *args:{
        'kasiqa':dict(planned=True), 'product':dict(planned=True)})
    # The shared admin may already have outstanding project work in a full run.
    with SessionLocal() as db:
        actor = User(username='report_no_agent', password_hash='unused')
        db.add(actor)
        db.commit()
        headers = {'Authorization':'Bearer '+create_token(actor)}
        assert set(client.get(URL, headers=headers).json()) == {'date'}
        project = Project(title='本人项目', product='票务', settings={'roles':{str(actor.id):['产品']}})
        db.add(project)
        db.flush()
        ticket = Entry(kind='tickets', project_id=project.id, fields={
            'status':'待处理', 'assignee':actor.id, 'title':'本人待办'})
        db.add(ticket)
        db.commit()
        report = client.get(URL, headers=headers).json()
        assert set(report) == {'date','inbox'}
        assert [row['key'] for row in report['inbox']] == [f'delivery:{project.id}:tickets:{ticket.id}']
    assert client.post('/api/platform/product',headers=headers,json={'question':'退票规则'}).status_code==403
    assert client.get('/api/jobs',headers=headers).status_code==403


def test_delegated_work_is_isolated_and_actionable(client, monkeypatch):
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    from app.ai_platform import work_report as wr

    local = datetime(2026, 12, 20, 1, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(wr, "now", lambda: local)
    current = local.astimezone(timezone.utc).replace(tzinfo=None)
    yesterday = current - timedelta(hours=2)
    with SessionLocal() as db:
        user = User(username='delegating_qa', password_hash='unused')
        add_tester(db, user)
        db.flush()
        headers = {'Authorization': 'Bearer ' + create_token(user)}

        def add_job(key, status, *, card=None, personal=False, when=current, story=True):
            cards = [{"type": "zentao_story"}] if story else []
            if card:
                cards.append(card)
            state = dict(library_id=1, messages=[dict(cards=cards)])
            if not personal:
                state['delegation'] = dict(employee='kasiqa', sources=['knowledge'], note='private-input')
            db.add(GenerationJob(id=key, title=key, owner=user.username, status=status,
                                 state=state, updated_at=when))

        add_job('qa-self', 'tasks', personal=True)
        add_job('qa-busy', 'analysis')
        add_job('qa-generating', 'generating')
        add_job('qa-reading', 'reading', story=False)
        add_job('qa-read-failed', 'tasks', story=False)
        add_job('qa-needs-retry', 'failed')
        add_job('qa-needs-approval', 'drafts', when=yesterday, card={
            'type': 'case_drafts', 'items': [{'draft_id': 'a'}, {'draft_id': 'b', 'discarded': True}]})
        add_job('qa-needs-decision', 'decision', card={
            'type': 'decision_card', 'questions': [{'id': 'q'}]})
        add_job('qa-completed', 'completed')
        add_job('qa-completed-old', 'completed', when=yesterday)

        for target, when, detail in [('qa-self', current, ''), ('qa-busy', current, '测试数字员工 · 小卡'),
                                     ('qa-busy', current, '测试数字员工 · 小卡'),
                                     ('qa-needs-approval', yesterday, '测试数字员工 · 小卡'),
                                     ('qa-needs-approval', current, '测试数字员工 · 小卡')]:
            db.add(Operation(actor=user.username, action='提交需求分析', target=target,
                             created_at=when, detail=detail))
        wr.record_work(db, user.username, generated=3, reused=1)
        wr.record_work(db, user.username, delegated=True, generated=8, reused=4)
        db.commit()

    report = client.get(URL, headers=headers).json()
    assert 'private-input' not in str(report)
    assert 'qa-needs-approval' not in client.get(URL).text
    qa = report['kasiqa']
    assert (qa['analyses'], qa['generated'], qa['reused'], qa['reviews']) == (1, 3, 1, 0)
    assert [t['id'] for t in qa['tasks']] == ['qa-self']
    delegated = report['delegated']
    assert (delegated['analyses'], delegated['generated'], delegated['reused']) == (1, 8, 4)
    assert delegated['reviews'] == delegated['clarifications'] == 1
    assert {t['id'] for t in delegated['running']} == {'qa-reading', 'qa-generating', 'qa-busy'}
    assert [t['id'] for t in delegated['completed']] == ['qa-completed']
    tasks = {t['id']: t for t in delegated['tasks']}
    assert set(tasks) == {'qa-read-failed', 'qa-needs-retry', 'qa-needs-approval', 'qa-needs-decision'}
    assert tasks['qa-read-failed']['retry_read']
    assert not tasks['qa-needs-retry']['retry_read']

    with SessionLocal() as db:
        db.merge(Profile(user_id=user.id, jobs=['PM']))
        db.commit()
    visible = client.get(URL, headers=headers).json()
    assert 'kasiqa' not in visible and 'delegated' not in visible
