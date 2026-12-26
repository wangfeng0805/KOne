"""Write summaries in the same transaction as the change. Never serialize request bodies."""
from ..models import BatchChange, Operation, STATUSES as CASE_STATUSES

STATUSES = {**CASE_STATUSES, "deleted": "已删除"}

LABELS = dict(environments="适用环境", projects="适用项目", tags="标签", priority="优先级", status="状态", title="标题", steps="步骤及预期",
              product="产品", module_name="模块", menu_l1="一级菜单", menu_l2="二级菜单",
              module_id="目录", requirement_ids="需求 ID", version="业务版本", keywords="关键词",
              precondition="前置条件", case_type="类型", stage="阶段", prd_doc="需求文档",
              design_doc="设计文档", bug_ids="Bug ID", library_id="用例库")


def record(db, actor, action, target, detail=""):
    op = Operation(actor=actor, action=action, target=str(target), detail=detail)
    db.add(op)
    return op


def case_change(db, actor, action, case, before, description=""):
    changes = []
    for key, old in before.items():
        value = getattr(case, key)
        if value == old:
            continue
        label = LABELS.get(key, key)
        if key in ("priority", "status", "version", "requirement_ids"):
            def display(x):
                return f"P{x}" if key == "priority" else STATUSES.get(x, x) or "空"
            label += f" {display(old)} → {display(value)}"
        changes.append(label)
    if changes or not before:
        op = record(db, actor, action, f"#{case.id} {case.title}",
               " · ".join(filter(None, [f"R{case.revision}", description, "，".join(changes)])))


        if changes:
            db.flush()
            attach(db, op, [batch_item(case, before)])


def attach(db, op, changes):
    db.add(BatchChange(operation_id=op.id, changes=changes,
                       search_text="\n".join(f"#{i['id']} {i['title']}" for i in changes)))


def batch_item(case, before):
    changed = [key for key in before if getattr(case, key) != before[key]]
    hierarchy = ["module_id", "product", "module_name", "menu_l1", "menu_l2"]
    if set(changed).intersection(hierarchy):
        changed = list(dict.fromkeys(changed + hierarchy))
    return dict(id=case.id, title=case.title, revision=case.revision,
                before={k:before[k] for k in changed}, after={k:getattr(case,k) for k in changed})


def describe(values):
    parts = []
    for key, value in values.items():
        if key == 'module_id' and 'product' in values:
            continue
        if key in ('projects', 'tags'):
            value = '、'.join('标准通用' if key == 'projects' and v == '*' else v for v in value)
        if key == 'steps':
            value = '；'.join(f"{s.get('step','')} → {s.get('expected','')}" for s in value)
        if key == 'priority':
            value = f"P{value}"
        if key == 'status':
            value = STATUSES.get(value, value)
        parts.append(f"{LABELS.get(key,key)} {value or '空'}")
    return '，'.join(parts)


def batch_record(db, actor, changes, selected=None, *, legacy_key=None, created_at=None):
    if not changes:
        return None
    summary = '；'.join(dict.fromkeys(describe(item['after']) for item in changes))
    target = f"{len(changes)} 条用例"
    if selected and selected != len(changes):
        target += f"（选中 {selected} 条）"
    op = Operation(actor=actor, action="批量修改", target=target,
                   detail=("历史补录 · " if legacy_key else "") + "设置为 " + summary)
    if created_at:
        op.created_at = created_at
    db.add(op)
    db.flush()
    db.add(BatchChange(operation_id=op.id, changes=changes, legacy_key=legacy_key,
                       search_text="\n".join(f"#{i['id']} {i['title']}" for i in changes)))
    return op.id
