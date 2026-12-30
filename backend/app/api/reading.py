"""Review only the original document's authorised, currently attached evidence."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from ..db import get_db
from ..models import ArchiveDocument, FeatureSpec, User
from ..services import archive_knowledge, design_graph, document_flow, feature_prd, product_citations, visual_review as vr
from ..services.audit import record
from ..services.auth import current_user, require_qa
from .features import document_user, author_only

router = APIRouter(prefix="/api/enterprise", tags=["图文与影响"])


@router.get("/product-citations/{passage_id}")
def product_citation(passage_id: str, response: Response, learn: bool = False,
                     db: Session = Depends(get_db), user: User = Depends(current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    return product_citations.read(db, user, passage_id, learn)


@router.get("/product-citations/{passage_id}/images/{key}")
def product_picture(passage_id: str, key: str, learn: bool = False, db: Session = Depends(get_db),
                    user: User = Depends(current_user)):
    data, mime = product_citations.image(db, user, passage_id, learn, key)
    return Response(data, media_type=mime, headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'", "Cross-Origin-Resource-Policy": "same-origin",
    })


class Node(BaseModel):
    id: str = Field(min_length=1, max_length=128, pattern=r"^[\w.-]+$")
    label: str = Field(min_length=1, max_length=500)
    box: list[int] | None = Field(None, max_length=4)


class Edge(BaseModel):
    source: str = Field(min_length=1, max_length=128)
    target: str = Field(min_length=1, max_length=128)
    condition: str = Field("", max_length=500)


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["parse","approve","bind","withdraw"]
    budget: int = Field(0,ge=0,le=200,strict=True)
    key: str = Field("",max_length=64)
    revision: int = Field(0,ge=0)
    text: str = Field("",max_length=60000)
    nodes: list[Node] = Field(default_factory=list,max_length=600)
    edges: list[Edge] = Field(default_factory=list,max_length=1200)
    frame: str = Field("",max_length=128)
    module: str = Field("",max_length=128)


class Batch(BaseModel):
    library_id: int = Field(1,gt=0)
    ids: list[int] = Field(min_length=1,max_length=50)
    budget: int = Field(0,ge=0,le=200,strict=True)


@router.post("/archive/batch-reading")
def batch(body:Batch, db:Session=Depends(get_db), user:User=Depends(require_qa)):
    docs = db.query(ArchiveDocument).filter(ArchiveDocument.id.in_(body.ids),
                                          ArchiveDocument.library_id==body.library_id).all()
    if len(docs)!=len(set(body.ids)):
        raise HTTPException(404,"归档文档不存在或不属于此库")
    result=vr.enqueue(db,docs,user.username,body.budget)
    record(db,user.username,"批量图文解析",result["batch"] or "无新图",f"排队 {result['queued']} 张 · 调用上限 {body.budget}")
    db.commit()
    return result


@router.get("/archive/batch-reading/{bid}")
def progress(bid:str, db:Session=Depends(get_db), user:User=Depends(require_qa)):
    b=db.get(vr.ReadingBatch,bid)
    if not b or b.actor!=user.username:
        raise HTTPException(404,"批次不存在")
    rows=db.query(vr.Reading.status,vr.Reading.archive_id).filter_by(batch_id=b.id).all()
    return dict(total=b.total, pending=sum(s in ("queued","running") for s,_ in rows),
                failed=sorted({aid for s,aid in rows if s=="failed" and aid}),
                used=b.budget-b.remaining, budget=b.budget)


def _feature(feature_id:int,library_id:int=Query(1,ge=1),db:Session=Depends(get_db),user:User=Depends(document_user)):
    return db,user,feature_prd.feature(db,library_id,feature_id),not author_only(db,user)


def _archive(doc_id:int,library_id:int=Query(1,ge=1),db:Session=Depends(get_db),user:User=Depends(require_qa)):
    doc=db.query(ArchiveDocument).filter_by(id=doc_id,library_id=library_id).first()
    if not doc:
        raise HTTPException(404,"找不到该归档文档")
    return db,user,doc,True


def _view(context,key="",change=None):
    db,user,doc,shared=context
    feature=isinstance(doc,FeatureSpec)
    lib=doc.library_id
    items={i['key']:i for i in vr.resources(db,doc)}
    if key and key not in items:
        raise HTTPException(409,"图片已变化，请重开文档")
    selected=items.get(key) if key else next(iter(items.values()),None)
    ref=({"image_id":selected["image_id"]} if selected else {}) if feature else {"archive_id":doc.id}
    outcome=None
    if change:
        if change.action=="parse":
            outcome=vr.enqueue(db,[doc],user.username,change.budget,key=key,force=bool(key))
            record(db,user.username,"解析文档配图",doc.id,f"排队 {outcome['queued']} 张 · 调用上限 {change.budget}")
        elif change.action=="bind" and ref:
            design_graph.bind(db,lib,change.frame,change.module,**ref)
            record(db,user.username,"绑定设计模块",doc.id,change.frame)
        elif not key:
            raise HTTPException(422,"请先选择配图")
        elif change.action=="approve":
            vr.approve(db,doc,selected,change,user.username)
        elif change.action=="withdraw":
            row=db.get(vr.Reading,key)
            if not row or row.revision!=change.revision or row.status in ("queued","running"):
                raise HTTPException(409,"记录已变化，请刷新后核对")
            row.approved=None
            record(db,user.username,"撤回图文确认",doc.id,key[:12])
        try:
            db.commit()
        except StaleDataError:
            db.rollback()
            raise HTTPException(409,"图片解析已更新，请重新打开核对") from None
    # Only send the selected image's payload, not every OCR word on an 80-page scan.
    if items:
        rows=db.query(vr.Reading.key,vr.Reading.status,vr.Reading.revision,vr.Reading.message,
                      vr.Reading.approved.is_not(None)).filter(
            vr.Reading.key.in_(items)).all()
        for k,status,rev,msg,confirmed in rows:
            items[k].update(status=status,revision=rev,message=msg,confirmed=confirmed)
        row=db.get(vr.Reading,selected['key'])
        if row:
            selected.update(graph=row.extraction or {},approved=row.approved)
    design=design_graph.report(db,lib,include_shared=shared,**ref) if ref else {}
    native=document_flow.extract(doc.current_prd if feature else doc.body_text)
    return dict(images=list(items.values()),selected=selected['key'] if selected else "",design=design,
                native=native,outcome=outcome)


@router.get("/features/{feature_id}/reading")
def feature_read(key:str="", context=Depends(_feature)):
    return _view(context,key)


@router.post("/features/{feature_id}/reading")
def feature_change(change:Change,context=Depends(_feature)):
    return _view(context,change.key,change)


@router.get("/archive/{doc_id}/reading")
def archive_read(key:str="",context=Depends(_archive)):
    return _view(context,key)


@router.post("/archive/{doc_id}/reading")
def archive_change(change:Change,context=Depends(_archive)):
    db, _, doc, _ = context
    if archive_knowledge.is_retired_prd_origin(db, doc):
        raise HTTPException(409, archive_knowledge.RETIRED_PRD_REASON)
    return _view(context,change.key,change)
