"""Read dashboards and apply one explicitly scoped human clarification."""
from fastapi import APIRouter, Depends, Response, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from scripts import evaluate_matrix as scoring

from ..ai_platform import tracing, gateway
from ..db import SessionLocal, get_db
from ..services import jobs, matrix, matrix_batches, group_decisions
from ..models.platform import EvaluationSummary
from ..services import insights
from ..services.auth import current_user, require_qa, require_admin
from ..services.audit import record

router = APIRouter(prefix='/api', tags=['研发决策与效能'])


class SharedAnswer(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    revision: int = Field(gt=0)
    key: str = Field(min_length=1, max_length=64)
    ids: list[str] = Field(min_length=1, max_length=100)
    answer: str = Field(min_length=1, max_length=2000)


@router.get('/jobs/{job_id}/matrix/decisions')
def suggestions(job_id: str, response: Response, user=Depends(require_qa), db=Depends(get_db)):
    response.headers['Cache-Control'] = 'private, no-store'
    job = jobs.load(db,user.username,job_id)
    card = group_decisions.current(job)
    return dict(revision=card['revision'], groups=group_decisions.suggestions(db,job,card))


@router.post('/jobs/{job_id}/matrix/decisions')
def decide(job_id: str, body: SharedAnswer, user=Depends(require_qa)):
    with matrix_batches.edit(job_id), gateway.track(user.username,job_id), SessionLocal() as db:
        job = matrix_batches.lock_job(db,user.username,job_id)
        card = group_decisions.apply(db,job,body)
        jobs.save(job)
        tracing.snapshot(db,job,'归并澄清',card['group_history'][-1],kind='action')
        view = matrix.display(db,job,card)
        db.commit()
        return view

@router.get('/insights/cockpit')
def cockpit(response: Response, user=Depends(current_user), db=Depends(get_db)):
    response.headers['Cache-Control']='private, no-store'
    return insights.cockpit(db,user)


@router.get('/insights/efficiency')
def efficiency(response: Response, days:int=Query(30), user=Depends(current_user), db=Depends(get_db)):
    if days not in (7,30,90):
        raise HTTPException(422,'可选择近 7、30 或 90 日')
    response.headers['Cache-Control']='private, no-store'
    return insights.efficiency(db,user,days)


class Samples(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    name: str = Field(min_length=1,max_length=80)
    labels: str = Field(min_length=2,max_length=2_000_000)
    current: str = Field(min_length=2,max_length=4_000_000)
    baseline: str = Field('',max_length=4_000_000)


@router.post('/insights/evaluate')
def evaluate(body: Samples, response: Response, user=Depends(require_admin), db=Depends(get_db)):
    response.headers['Cache-Control']='private, no-store'
    try:
        labels=scoring.parse(body.labels, TypeAdapter(scoring.Labels))
        if not labels or not all(labels.values()):
            raise ValueError('标注集和每个样本的必测规则均不能为空')
        schema=TypeAdapter(dict[scoring.Key,scoring.Snapshot])
        current=scoring.compare(labels, scoring.parse(body.current,schema))
        baseline=scoring.compare(labels, scoring.parse(body.baseline,schema)) if body.baseline else None
    except (ValueError,RecursionError) as exc:
        raise HTTPException(422,str(exc) if isinstance(exc,ValueError) else '请检查样本层级') from None
    new=scoring.added(current,baseline) if baseline else current['issues']
    resolved=scoring.added(baseline,current) if baseline else []
    worse=bool(baseline and any(current[k]['rate'] is not None and baseline[k]['rate'] is not None
                               and current[k]['rate']>baseline[k]['rate'] for k in scoring.METRICS))
    summary=dict(current={k:current[k] for k in scoring.METRICS},
                 baseline={k:baseline[k] for k in scoring.METRICS} if baseline else None,
                 samples=len(labels),new_count=len(new),fixed_count=len(resolved),
                 regressed=(bool(new) or worse) if baseline else None)
    db.add(EvaluationSummary(actor=user.username,name=body.name,summary=summary))
    record(db,user.username,'矩阵样本评测',len(labels),'已保存汇总，不保存原始样本')
    db.commit()
    return dict(summary,new=new,resolved=resolved,issues=current['issues'])


@router.get('/insights/evaluate')
def history(response: Response, user=Depends(require_admin), db=Depends(get_db)):
    response.headers['Cache-Control']='private, no-store'
    rows=db.query(EvaluationSummary).order_by(EvaluationSummary.id.desc()).limit(30)
    return [dict(id=r.id,name=r.name,at=r.created_at,actor=r.actor,**r.summary) for r in rows]
