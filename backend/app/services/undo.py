"""Each reversible operation owns the right to undo its active items only."""
from fastapi import HTTPException

from ..models import BatchChange, CaseHistory, Operation, TestCase
from . import cases, case_steps, credential_guard
from .audit import attach, describe


def inspect_items(db, items, lock=False):
    query = db.query(TestCase).filter(TestCase.id.in_(items.keys())).order_by(TestCase.id)
    rows = {c.id:c for c in (query.with_for_update() if lock else query)}
    conflicts = set(items) - rows.keys()
    later = []
    for cid,c in rows.items():
        item = items[cid]
        if credential_guard.display(c, item["before"]) != item["before"] or (
                c.status == "deleted" and credential_guard.restricted(c)):
            conflicts.add(cid)
        if c.status == "deleted" and item["after"].get("status") != "deleted":
            conflicts.add(cid)
        required_files = case_steps.file_ids(item["before"].get("steps", []))
        if required_files and not required_files.issubset({a.id for a in c.attachments}):
            conflicts.add(cid)
        if c.revision > item["revision"]:
            later.append(cid)
        if any(getattr(c,k) != v for k,v in item["after"].items()):
            conflicts.add(cid)
    if later:
        for h in db.query(CaseHistory).filter(CaseHistory.case_id.in_(later)):
            item = items[h.case_id]
            if h.revision > item["revision"] and any(h.snapshot.get(k) != v for k,v in item["after"].items()):
                conflicts.add(h.case_id)
    return rows, conflicts


def preview(db, batch):
    items = {i['id']:i for i in batch.changes}
    rows, conflicts = inspect_items(db, items)
    result = []
    for cid,i in items.items():
        state = 'undone' if i.get('undone_by') or batch.undo_id else 'conflict' if cid in conflicts else 'ready'
        current = describe({k:getattr(rows[cid],k) for k in i['after']}) if cid in rows else '用例已删除'
        result.append(dict(id=cid,title=i['title'],before=describe(i['before']),after=describe(i['after']),
                           current=current,state=state,revision=i['revision'],
                           restore_deleted=i['after'].get('status')=='deleted',
                           delete_again=i['before'].get('status')=='deleted'))
    return [credential_guard.display(rows[item["id"]], item) if item["id"] in rows else item
            for item in credential_guard.redact_credentials(result, sources=batch.changes)]


def apply(db, user, batch, body):
    items = {i['id']: i for i in batch.changes}
    ids = set(body.ids) if body else set(items)
    if not ids or not ids <= items.keys():
        raise HTTPException(422, "选择的用例不属于本次操作")
    chosen = {cid:items[cid] for cid in sorted(ids)}
    if batch.undo_id or any(i.get('undone_by') for i in chosen.values()):
        raise HTTPException(409, "操作已被回退，请刷新明细")
    if body and body.revisions and any(body.revisions.get(cid)!=i['revision'] for cid,i in chosen.items()):
        raise HTTPException(409, "明细已变化，请重新确认")
    rows, conflicts = inspect_items(db, chosen, lock=True)
    if conflicts:
        names = '、'.join(f'#{i}' for i in sorted(conflicts)[:10])
        raise HTTPException(409, f"{names} 存在冲突，本次未写入。请核对最新明细后跳过冲突项。")
    op_id = batch.operation_id
    note = f"回退操作 #{op_id}"
    log = Operation(actor=user.username, action="批量回退" if len(ids)>1 else "单条回退",
                    target=f"原操作 #{op_id}", detail=f"已恢复 {len(ids)} 条用例的原值")
    db.add(log)
    db.flush()
    inverse = []
    for cid,i in chosen.items():
        c = rows[cid]
        previous = c.revision
        cases.update_case(db, c, i['before'], user.display_name or user.username, note, lifecycle=True)
        if previous == c.revision or any(getattr(c,k)!=v for k,v in i['before'].items()):
            raise HTTPException(409, f"用例 #{cid} 的目录或内容已变化，未执行回退")
        inverse.append(dict(id=cid,title=c.title,revision=c.revision,before=i['after'],after=i['before'],parent=op_id))
    attach(db,log,inverse)
    # Undoing an undo reactivates its source for exactly these cases. Rebase the
    # conflict check to this new revision, without erasing old revision history.
    parent_id = next(iter(chosen.values())).get('parent')
    child_id, active = op_id, True
    while parent_id:
        parent = db.query(BatchChange).filter_by(operation_id=parent_id).with_for_update().one()
        updated = []
        for i in parent.changes:
            if i['id'] in ids:
                if active and i.get('undone_by') != child_id:
                    raise HTTPException(409, "关联操作已变化，请从最新回退记录操作")
                i = dict(i, undone_by=None if active else child_id, revision=rows[i['id']].revision)
            updated.append(i)
        parent.changes = updated
        parent.undo_id = None if any(not i.get('undone_by') for i in updated) else log.id
        child_id, parent_id, active = parent_id, updated[0].get('parent'), not active
    batch.changes = [dict(i,undone_by=log.id) if i['id'] in ids else i for i in batch.changes]
    if all(i.get('undone_by') for i in batch.changes):
        batch.undo_id = log.id
    db.commit()
    cases.sync_index(db,list(ids))
    return {'updated':len(ids),'operation_id':log.id}
