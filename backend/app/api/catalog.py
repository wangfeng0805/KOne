"""用例库与模块树。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import CASE_TYPES, SOURCES, STAGES, STATUSES, Library, Module, TestCase, User
from ..schemas import LibraryIn, ModuleIn, ModuleUpdate
from ..services import cases as case_svc
from ..services.auth import current_user, require_admin
from ..services.modules import subtree_ids, tree

router = APIRouter(prefix="/api", tags=["catalog"])


@router.get("/meta")
def meta(_: User = Depends(current_user)):
    return {"case_types": CASE_TYPES, "stages": STAGES, "statuses": STATUSES, "sources": SOURCES,
            "priorities": [1, 2, 3, 4]}


@router.get("/libraries")
def list_libraries(db: Session = Depends(get_db), _: User = Depends(current_user)):
    return [{"id": l.id, "name": l.name, "description": l.description}
            for l in db.query(Library).order_by(Library.sort, Library.id)]


@router.post("/libraries")
def create_library(body: LibraryIn, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    if db.query(Library).filter_by(name=body.name).first():
        raise HTTPException(400, "用例库已存在")
    lib = Library(name=body.name, description=body.description)
    db.add(lib)
    db.commit()
    return {"id": lib.id, "name": lib.name, "description": lib.description}


@router.get("/libraries/{library_id}/modules")
def module_tree(library_id: int, db: Session = Depends(get_db), _: User = Depends(current_user)):
    return tree(db, library_id)


@router.post("/modules")
def create_module(body: ModuleIn, db: Session = Depends(get_db), _: User = Depends(current_user)):
    if db.query(Module).filter_by(library_id=body.library_id, parent_id=body.parent_id,
                                  name=body.name).first():
        raise HTTPException(400, "同级已存在同名模块")
    m = Module(**body.model_dump())
    db.add(m)
    db.commit()
    return {"id": m.id}


@router.put("/modules/{module_id}")
def update_module(module_id: int, body: ModuleUpdate, db: Session = Depends(get_db),
                  _: User = Depends(current_user)):
    m = db.get(Module, module_id)
    if not m:
        raise HTTPException(404, "模块不存在")
    data = body.model_dump(exclude_unset=True)
    if "parent_id" in data and data["parent_id"] in subtree_ids(db, module_id):
        raise HTTPException(400, "不能移动到自身或子模块下")
    for k, v in data.items():
        setattr(m, k, v)
    db.commit()
    # 模块路径变化会影响检索文本
    ids = [cid for (cid,) in db.query(TestCase.id).filter(TestCase.module_id.in_(subtree_ids(db, module_id)))]
    case_svc.sync_index(db, ids)
    return {"ok": True}


@router.delete("/modules/{module_id}")
def delete_module(module_id: int, db: Session = Depends(get_db), _: User = Depends(current_user)):
    ids = subtree_ids(db, module_id)
    if db.query(TestCase).filter(TestCase.module_id.in_(ids), TestCase.status != "deprecated").count():
        raise HTTPException(400, "模块下仍有用例，请先移动或废弃")
    db.query(Module).filter(Module.id == module_id).delete()
    db.commit()
    return {"ok": True}
