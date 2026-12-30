"""用例库与模块树。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..services.audit import record
from ..services.scope import customers, STANDARD
from ..db import get_db
from ..models import CASE_TYPES, SOURCES, STAGES, STATUSES, Library, Module, TestCase, User
from ..schemas import LibraryIn, ModuleIn, ModuleUpdate
from ..services import cases as case_svc
from ..services.auth import require_qa, require_admin
from ..services.modules import module_paths, subtree_ids, tree, validate_path

router = APIRouter(prefix="/api", tags=["catalog"])


@router.get("/meta")
def meta(user: User = Depends(require_qa)):
    return {"case_types": CASE_TYPES, "stages": STAGES, "statuses": STATUSES, "sources": SOURCES,
            "priorities": [1, 2, 3, 4],
            "automation": {"enabled": False, "reason": "通用自动执行规划中。要验证次卡转赠，请从「测试执行中心」创建执行批次。"}}


@router.get("/libraries")
def list_libraries(db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return [{"id": l.id, "name": l.name, "description": l.description}
            for l in db.query(Library).order_by(Library.sort, Library.id)]


@router.post("/libraries")
def create_library(body: LibraryIn, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    if db.query(Library).filter_by(name=body.name).first():
        raise HTTPException(400, "用例库已存在")
    lib = Library(name=body.name, description=body.description)
    from ..ai_platform.spaces import bind
    db.add(lib)
    db.flush()
    bind(db, lib.id)
    record(db, user.username, "创建用例库", body.name)
    db.commit()
    return {"id": lib.id, "name": lib.name, "description": lib.description}


@router.get("/libraries/{library_id}/scope")
def scope_options(library_id: int, db: Session = Depends(get_db), _: User = Depends(require_qa)):
    projects, tags, creators, updaters = set(), set(), set(), set()
    environments, rule_customers = set(), set()
    rows = db.query(TestCase.projects, TestCase.tags, TestCase.owner, TestCase.updated_by, TestCase.environments).filter(
        TestCase.status != "deleted", TestCase.library_id == library_id)
    for keys, labels, creator, updater, envs in rows.yield_per(1000):
        environments.update(envs)
        projects.update(keys)
        tags.update(labels)
        if creator:
            creators.add(creator)
        if updater:
            updaters.add(updater)
    # Extract only scope names, never transfer all case steps or custom text.
    if db.get_bind().dialect.name == "postgresql":
        sql = """SELECT DISTINCT r->>'customer', r->>'project', r->>'environment'
                 FROM test_cases c, json_array_elements(c.steps) s,
                      json_array_elements(CASE WHEN json_typeof(s->'expected_overrides') = 'array'
                          THEN s->'expected_overrides' ELSE '[]'::json END) r
                 WHERE c.library_id=:lib AND c.status != 'deleted'"""
    else:
        sql = """SELECT DISTINCT json_extract(r.value,'$.customer'), json_extract(r.value,'$.project'),
                      json_extract(r.value,'$.environment')
                 FROM test_cases c, json_each(c.steps) s, json_each(s.value,'$.expected_overrides') r
                 WHERE c.library_id=:lib AND c.status != 'deleted'"""
    for customer, project, env in db.execute(text(sql), {"lib": library_id}):
        if customer:
            rule_customers.add(customer)
        if project:
            projects.add(project)
        if env:
            environments.add(env)
    projects.discard(STANDARD)
    return {"projects": sorted(projects), "tags": sorted(tags), "environments": sorted(environments),
            "customers": sorted(rule_customers.union(customers(sorted(projects)))),
            "creators": sorted(creators), "updaters": sorted(updaters)}


@router.get("/libraries/{library_id}/modules")
def module_tree(library_id: int, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    return tree(db, library_id)


def _directory_name(db: Session, library_id: int, parent_id: int | None, name: str | None,
                    current_id: int | None = None) -> str:
    name = (name or "").strip()
    if not name or len(name) > 128 or any(ch in name for ch in "/>＞"):
        raise HTTPException(422, "目录名称需为 1 至 128 个字符，不能含路径分隔符 / 或 >")
    if parent_id is not None:
        parent = db.get(Module, parent_id)
        if not parent or parent.library_id != library_id:
            raise HTTPException(422, "上级目录不存在或不属于当前用例库")
    siblings = db.query(Module).filter_by(library_id=library_id, parent_id=parent_id, name=name)
    if siblings.filter(Module.id != current_id).first():
        raise HTTPException(400, "同级已存在同名模块")
    return name


@router.post("/modules")
def create_module(body: ModuleIn, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    if not db.query(Library.id).filter_by(id=body.library_id).with_for_update().first():
        raise HTTPException(404, "用例库不存在")
    name = _directory_name(db, body.library_id, body.parent_id, body.name)
    validate_path(module_paths(db, body.library_id).get(body.parent_id, "") + "/" + name)
    m = Module(**body.model_dump(exclude={"name"}), name=name)
    db.add(m)
    record(db, user.username, "创建目录", body.name)
    db.commit()
    return {"id": m.id}


@router.put("/modules/{module_id}")
def update_module(module_id: int, body: ModuleUpdate, db: Session = Depends(get_db),
                  user: User = Depends(require_qa)):
    library_id = db.query(Module.library_id).filter_by(id=module_id).scalar()
    if library_id is None:
        raise HTTPException(404, "模块不存在")
    db.query(Library.id).filter_by(id=library_id).with_for_update().one()
    m = db.get(Module, module_id)
    if not m:
        raise HTTPException(404, "模块不存在")
    old_path = module_paths(db, library_id)[module_id]
    subtree = subtree_ids(db, module_id)
    data = body.model_dump(exclude_unset=True)
    parent_id = data.get("parent_id", m.parent_id)
    if parent_id in subtree:
        raise HTTPException(400, "不能移动到自身或子模块下")
    m.name = _directory_name(db, library_id, parent_id, data.get("name", m.name), module_id)
    m.parent_id = parent_id
    if body.sort is not None:
        m.sort = body.sort
    db.flush()
    paths = module_paths(db, library_id)
    new_path = paths[module_id]
    ids = []
    if old_path != new_path:
        for mid in subtree:
            validate_path(paths[mid])
        cases = db.query(TestCase).filter(TestCase.library_id == library_id,
                                          TestCase.module_id.in_(subtree)).order_by(TestCase.id)
        note = f"调整目录 {old_path} → {new_path}"
        if len(note) > 256:
            note = f"调整目录 #{module_id}，完整路径见操作日志"
        for case in cases.with_for_update():
            case_svc.update_case(db, case, {"module_id": case.module_id}, user.display_name or user.username,
                                 note, lifecycle=True, directory_paths=paths)
            ids.append(case.id)
    record(db, user.username, "修改目录", f"#{module_id} {old_path} → {new_path}", f"同步 {len(ids)} 条用例")
    db.commit()
    case_svc.sync_index(db, ids)
    return {"ok": True, "updated": len(ids)}


@router.delete("/modules/{module_id}")
def delete_module(module_id: int, db: Session = Depends(get_db), user: User = Depends(require_qa)):
    ids = subtree_ids(db, module_id)
    if db.query(TestCase).filter(TestCase.module_id.in_(ids), TestCase.status != "deprecated").count():
        raise HTTPException(400, "模块下仍有用例，请先移动或废弃")
    node = db.get(Module, module_id)
    if not node:
        raise HTTPException(404, "模块不存在")
    old_name = node.name
    db.query(Module).filter(Module.id == module_id).delete()
    record(db, user.username, "删除目录", f"#{module_id} {old_name}")
    db.commit()
    return {"ok": True}
