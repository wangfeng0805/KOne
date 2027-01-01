"""Period comparisons use Beijing calendar dates. No private prompts or test records leave this module."""
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
from statistics import median

from sqlalchemy import func

from ..ai_platform import work_report
from ..models import Operation, WorkEvent, Feedback, Run
from . import delivery, delivery_patrol, delivery_review, delivery_analysis, review_dispatch


def visible_projects(db, user):
    return [p.data() for p in db.query(delivery.Project).order_by(delivery.Project.id)
            if user.role == 'admin' or str(user.id) in p.settings['roles']]


def cockpit(db, user):
    projects = visible_projects(db, user)
    report = delivery_patrol.inspect(db, projects, user.id)
    missed = review_dispatch.missed_counts(db, projects, user)
    for p, item in zip(projects, report['projects']):
        item['missed'] = missed.get(p['id'], 0)
        item.update(name=p['product'] if p['kind']=='product' else p['title'], kind=p['kind'])
        for version in item['versions']:
            version.pop('evidence_token',None)
        for d in item['decisions']:
            d.pop('token',None)
    return report


def periods(db, user, start, end):
    dates = start.date(),end.date()
    utc = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    def scoped(q, model, bounds=utc):
        if user.role!='admin':
            q=q.filter(model.actor==user.username)
        column=model.day if model is WorkEvent else model.created_at
        return q.filter(column>=bounds[0],column<bounds[1])

    totals = dict(scoped(db.query(WorkEvent.kind,func.sum(WorkEvent.amount)), WorkEvent, dates)
                  .group_by(WorkEvent.kind).all())
    result = {k:totals.get('delegated.'+k,0) for k in (
        'auto_points','pending_points','auto_questions','pending_questions','checked','fixed',
        'issues','unchecked','generated','reused','autonomous','assisted','dispatched')}
    result.update(answered=totals.get('model',0)+totals.get('extract',0), empty=totals.get('empty',0))
    result['human_generated']=totals.get('generated',0)
    decisions = dict(scoped(db.query(Feedback.decision, func.count()),Feedback).group_by(Feedback.decision).all())
    adopted = sum(decisions.get(k,0) for k in ('edited','accepted'))
    result.update(adopted=adopted, edited=decisions.get('edited',0),decided=adopted+decisions.get('rejected',0))
    ops = scoped(db.query(Operation.detail), Operation,
                 (work_report._day_start(db,start),work_report._day_start(db,end)))
    sizes = [int(x.split()[0]) for x, in ops.filter(Operation.action=='归并澄清') if x and x.split()[0].isdigit()]
    result.update(combined=sum(sizes),groups=len(sizes))

    runs = scoped(db.query(Run), Run).filter(Run.status != 'blocked')
    stats = runs.with_entities(Run.agent,Run.task,Run.status,func.count(),func.count(Run.cost),func.sum(Run.cost),
                               func.sum(Run.elapsed_ms)).group_by(Run.agent,Run.task,Run.status)
    calls, scenes = Counter(), defaultdict(Counter)
    for agent,task,status,count,priced,cost,latency in stats:
        for row in (calls,scenes[f'{agent}.{task}']):
            row.update(calls=count,errors=count if status!='ok' else 0,cost=cost or 0,
                       unpriced=count-priced,latency=latency or 0)
    result.update({k:calls[k] for k in ('calls','errors','unpriced','cost')})
    result['scenes']=[dict(name=k,**v) for k,v in sorted(scenes.items(),key=lambda r:-r[1]['calls'])]
    return result


def delivery_stats(db, user, start, end):
    """Count lifecycle events and time to acceptance. Count one accepted SR, even after rework."""
    ids = [p['id'] for p in visible_projects(db,user)]
    Entry = delivery.Entry
    created = Entry.fields['created'].as_string()
    rows = db.query(Entry.kind,Entry.fields['title'].as_string(),Entry.fields['target_id'].as_integer(),
                    created,Entry.fields['category'].as_string(),Entry.fields['op'].as_string()).filter(
        Entry.project_id.in_(ids),Entry.kind.in_(['events','bugs','stories']),
        created>=start.isoformat()[:19],created<end.isoformat()[:19])
    accepted, counts = {}, Counter()
    for kind,title,target,when,category,op in rows:
        if kind=='bugs':
            bucket = {'线上生产':'production','迭代':'iteration','非生产':'nonproduction'}.get(category)
            if bucket:
                counts[bucket]+=1
        elif kind=='stories':
            counts['opened']+=1
        elif op=='story_review':
            counts['product_reviews']+=1
            counts['returns']+=int(title=='产品评审退回')
        elif op=='story_tech':
            counts['technical_reviews']+=1
            counts['technical_returns']+=int(title=='技术评审退回')
        elif title=='已验收':
            accepted[target]=max(when,accepted.get(target,''))
    hours = []
    accepted_stories=set()
    if accepted:
        for sid,initial in db.query(Entry.id,created).filter(Entry.id.in_(accepted),Entry.kind=='stories',
                Entry.project_id.in_(ids), Entry.fields['status'].as_string().in_(['已验收','已发布'])):
            accepted_stories.add(sid)
            if initial:
                hours.append((datetime.fromisoformat(accepted[sid])-datetime.fromisoformat(initial)).total_seconds()/3600)
    result={k:counts[k] for k in ('opened','production','iteration','nonproduction','product_reviews','returns',
                                 'technical_reviews','technical_returns')}
    result.update(accepted=len(accepted_stories),hours=round(median(hours),1) if hours else None)
    # Only costs tied to those SR jobs. Do not attribute general chat costs to accepted stories.
    link, review = delivery_analysis.ReviewJob, delivery_review.ReviewRound
    costs=db.query(review.story_id,func.sum(Run.cost),func.count(),func.count(Run.cost)).select_from(review).join(
        link,link.review_id==review.id).join(Run,Run.trace==link.job_id).filter(
        review.story_id.in_(accepted_stories),review.project_id.in_(ids),Run.created_at<end.astimezone(timezone.utc),
        Run.status != 'blocked')
    if user.role!='admin':
        costs=costs.filter(link.actor_id==user.id,Run.actor==user.username)
    by_story = costs.group_by(review.story_id).all() if accepted_stories else []
    priced=[cost for _,cost,n,known in by_story if n==known]
    result.update(priced_stories=len(priced),cost_per_story=sum(priced)/len(priced) if priced else None)
    return result


def efficiency(db,user,days):
    now = work_report.now()
    end=now.replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(days=1)
    start=end-timedelta(days=days)
    baseline=start-timedelta(days=days)
    return dict(scope='全平台' if user.role=='admin' else '本人', start=start.date(),end=now.date(),
                baseline=baseline.date(),current=periods(db,user,start,end),previous=periods(db,user,baseline,start),
                delivery=delivery_stats(db,user,start,end),prior_delivery=delivery_stats(db,user,baseline,start))
