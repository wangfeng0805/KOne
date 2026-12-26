"""模块树工具：路径计算、子树、禅道标准模块树初始化、按路径或叶子名解析模块。"""
import re

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session, load_only

from ..models import Module, TestCase

_ZENTAO_ID = re.compile(r"\(#\d+\)")

# 禅道「测试组标准产品测试用例库」完整模块树（保持禅道界面原始顺序）
ZENTAO_MODULE_TREE: list = [
    ("会员卡", ["次卡", "权益卡", "储值卡", "线下售卡"]),
    ("电子发票", ["电子发票账号管理", "业务电子发票账号管理", "票务订单后台申请开票"]),
    ("门票票务系统", ["无座票务", "门票票务", "线下票房"]),
    ("选座票务系统", ["选座票务", "线下配票"]),
    ("票务高级管理", ["ATK票务对接管理", "退票手续费规则", "保利套票对接", "麦座套票对接"]),
    ("商品管理系统", ["线上商城", "积分商城"]),
    "内容管理系统",
    "地图管理",
    "商户管理系统",
    ("营销优惠系统", [
        ("优惠券管理", ["票务优惠券", "商品优惠券", "会员卡优惠券", "通用券"]),
        ("促销优惠活动管理", ["票务促销活动", "商品促销活动"]),
        "渠道优惠管理",
        ("运营类销售", ["订单分享有礼", "分享有礼", "秒杀和多人拼团", "消费送券升级"]),
    ]),
    ("订单管理系统", ["门票订单管理", "门票退单管理", "门票重打审核", "选座订单管理", "选座退单管理", "门票选座公有"]),
    ("报表管理系统", ["GP对账及结算（apollo）"]),
    "Kiosk",
    ("小程序", ["用户", "票务", "会员", "商品", "地图", "前端", "项目详情", "座位图"]),
    "核销",
    ("会员基础管理", ["会员360"]),
    "系统基础设置",
    ("运维监控系统", ["Kiosk 监控系统"]),
    "售取票机",
    "多语言",
    "官网",
    ("企业管理员系统", [
        ("基础设置", ["消息推送基础设置"]),
    ]),
    ("数据报表系统", [
        "座票", "01选座统计表", "02门票统计表", "10商品订单报表", "25核销统计表",
        "30次卡报表", "40营销优惠报表", "多语言升级", "非脱敏数据导出", "增加BU字段及筛选功能",
    ]),
]

# 禅道模块简称(short)到标准模块路径的映射
MODULE_ALIASES: dict[str, str] = {
    "选座": "/选座票务系统/选座票务",
}


def seed_default_tree(db: Session, library_id: int, nodes: list | None = None) -> None:
    """首次初始化标准模块树。已使用的库必须保留用户对预置目录的改名与调层。"""
    if nodes is None and db.query(Module.id).filter_by(library_id=library_id).first():
        return

    def _walk(items: list, parent_id: int | None) -> None:
        for idx, item in enumerate(items, start=1):
            name, children = (item, []) if isinstance(item, str) else item
            m = db.query(Module).filter_by(library_id=library_id, parent_id=parent_id, name=name).first()
            if not m:
                m = Module(library_id=library_id, parent_id=parent_id, name=name, sort=idx * 10)
                db.add(m)
                db.flush()
            elif m.sort == 0:
                m.sort = idx * 10
            if children:
                _walk(children, m.id)

    _walk(ZENTAO_MODULE_TREE if nodes is None else nodes, None)


def module_paths(db: Session, library_id: int | None = None) -> dict[int, str]:
    q = db.query(Module.id, Module.parent_id, Module.name)
    if library_id:
        q = q.filter(Module.library_id == library_id)
    rows = {r.id: (r.parent_id, r.name) for r in q}
    cache: dict[int, str] = {}

    def path(mid: int, depth: int = 0) -> str:
        if mid in cache:
            return cache[mid]
        parent, name = rows[mid]
        p = (path(parent, depth + 1) if parent in rows and depth < 20 else "") + "/" + name
        cache[mid] = p
        return p

    return {mid: path(mid) for mid in rows}


def subtree_ids(db: Session, module_id: int) -> list[int]:
    lib = db.query(Module.library_id).filter(Module.id == module_id).scalar()
    children: dict[int | None, list[int]] = {}
    for mid, parent in db.query(Module.id, Module.parent_id).filter(Module.library_id == lib):
        children.setdefault(parent, []).append(mid)
    out, stack = [], [module_id]
    while stack:
        cur = stack.pop()
        out.append(cur)
        stack.extend(children.get(cur, []))
    return out


def tree(db: Session, library_id: int) -> list[dict]:
    counts = dict(db.query(TestCase.module_id, func.count(TestCase.id))
                  .filter(TestCase.library_id == library_id, TestCase.status.notin_(["deprecated", "deleted"]))
                  .group_by(TestCase.module_id).all())
    nodes = {m.id: {"id": m.id, "name": m.name, "parent_id": m.parent_id, "sort": m.sort,
                    "own_count": counts.get(m.id, 0), "children": []}
             for m in db.query(Module).filter(Module.library_id == library_id)}
    roots = []
    for n in nodes.values():
        (nodes[n["parent_id"]]["children"] if n["parent_id"] in nodes else roots).append(n)

    def finish(n):
        n["children"].sort(key=lambda c: (c["sort"], c["id"]))
        n["count"] = n["own_count"] + sum(finish(c) for c in n["children"])
        return n["count"]

    roots.sort(key=lambda c: (c["sort"], c["id"]))
    for r in roots:
        finish(r)
    return roots


def path_parts(path: str) -> tuple[list[str], bool]:
    """Normalize a module path and identify ZenTao shorthand without creating a directory."""
    cleaned = _ZENTAO_ID.sub("", path or "").strip()
    if not cleaned or cleaned == "/":
        return [], False
    raw_strip = cleaned.strip("/")
    # A user-specified absolute path is not a ZenTao shorthand, even when only a root is supplied.
    shorthand = not cleaned.startswith("/") or bool(_ZENTAO_ID.search(path))
    if shorthand and raw_strip in MODULE_ALIASES:
        cleaned = MODULE_ALIASES[raw_strip]
    parts = [p.strip() for p in re.split(r"[/>＞]", cleaned) if p.strip()]
    validate_path("/".join(parts))
    return parts, shorthand and len(parts) == 1


def ensure_path(db: Session, library_id: int, path: str) -> int | None:
    """把 '/会员卡/次卡(#12)'、'会员卡>次卡' 或禅道导出的纯叶子模块名 '次卡(#337)' 解析为模块 ID。"""
    parts, shorthand = path_parts(path)
    if not parts:
        return None
    # 禅道导出仅含叶子名（无路径分隔符）时，优先匹配库中已有模块节点，避免在根级重复创建
    if shorthand:
        existing = (db.query(Module)
                    .filter_by(library_id=library_id, name=parts[0])
                    .order_by(Module.id).first())
        if existing:
            return existing.id
    parent = None
    for name in parts:
        m = db.query(Module).filter_by(library_id=library_id, parent_id=parent, name=name).first()
        if not m:
            max_sort = (db.query(func.max(Module.sort))
                        .filter_by(library_id=library_id, parent_id=parent).scalar() or 0)
            m = Module(library_id=library_id, parent_id=parent, name=name, sort=max_sort + 10)
            db.add(m)
            db.flush()
        parent = m.id
    return parent


def split_hierarchy(path: str) -> tuple[str, str, str, str]:
    """把 '/产品/模块/一级菜单/二级菜单' 拆成 4 级字段；超过 4 级时第 4 级合并剩余路径。"""
    parts = [p.strip() for p in (path or "").strip("/").split("/") if p.strip()]
    p0 = parts[0] if len(parts) > 0 else ""
    p1 = parts[1] if len(parts) > 1 else ""
    p2 = parts[2] if len(parts) > 2 else ""
    p3 = "/".join(parts[3:]) if len(parts) > 3 else ""
    return p0, p1, p2, p3


def validate_path(path: str) -> None:
    if any(len(value) > 128 for value in split_hierarchy(path)):
        raise HTTPException(422, "各级目录最多 128 字，第四级及更深目录合计不能超过 128 字")
    if len(path.strip("/").split("/")) > 20:
        raise HTTPException(422, "目录不能超过 20 级")


def sync_hierarchy_fields(db: Session, library_id: int, data: dict, *, paths: dict[int, str] | None = None) -> dict:
    """保证 module_id 与 (product, module_name, menu_l1, menu_l2) 双向一致。"""
    fields = ("product", "module_name", "menu_l1", "menu_l2")
    levels = [str(data.get(k) or "").strip().strip("/") for k in fields]
    # Moves and revision restores pass a path map keyed by stable ID. Never recreate an old name here.
    if any(levels) and (paths is None or data.get("module_id") is None):
        full_path = "/" + "/".join(x for x in levels if x)
        data["module_id"] = ensure_path(db, library_id, full_path)
        paths = None
    if "module_id" in data:
        mid = data["module_id"]
        if paths is None and mid is not None:
            paths = module_paths(db, library_id)
        if mid is not None and mid not in paths:
            raise HTTPException(409, "目标目录已不存在或不属于当前用例库，请重新选择")
        data.update(zip(fields, split_hierarchy(paths[mid] if mid is not None else "")))
    return data


def backfill_case_hierarchy(db: Session) -> None:
    paths = module_paths(db)
    dirty = False
    # Repair the current cached fields left stale by old renames. Historical snapshots remain immutable.
    rows = db.query(TestCase).options(load_only(TestCase.module_id, TestCase.product, TestCase.module_name,
                                              TestCase.menu_l1, TestCase.menu_l2))
    levels = {mid: split_hierarchy(path) for mid, path in paths.items()}
    for case in rows.filter(TestCase.module_id.isnot(None)).yield_per(500):
        expected = levels.get(case.module_id)
        if not expected or expected == (case.product, case.module_name, case.menu_l1, case.menu_l2):
            continue
        case.product, case.module_name, case.menu_l1, case.menu_l2 = expected
        dirty = True
    if dirty:
        db.commit()
