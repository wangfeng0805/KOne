"""Product R&D, customer delivery and portfolio scoping through the real API."""
from test_core import client
from test_delivery import URL, member
from test_delivery_products import _body

from app.db import SessionLocal
from app.models import Library, Module
from app.services import delivery as rd


def _post(client, data, status=200, headers=None):
    res = client.post(URL, json=data, headers=headers or {})
    assert res.status_code == status, res.text
    return res.json().get("record")


def _workspace(client, project, headers=None):
    return client.get(URL, params={"project_id": project["id"]}, headers=headers or {}).json()


def test_product_create_registers_one_catalog_item_and_team_atomically(client):
    me = client.get(URL).json()["me"]
    pm, as_pm = member("portfolio_pm")
    lead, as_lead = member("portfolio_lead")
    other, outsider = member("portfolio_guest")
    with SessionLocal() as db:
        lib = Library(name="研发产品测试库")
        db.add(lib)
        db.commit()
        library_id = lib.id
    name = "测试专用产品"
    data = dict(op="product_create", product=name, pm=pm, lead=lead, library_id=library_id,
                roles={str(other): ["项目管理员"]}, release=other)
    _post(client, data, 403, as_pm)
    for bad in [dict(lead=98765000), dict(product="不/可"), dict(library_id=98765000), dict(product=" ")]:
        _post(client, {**data, **bad}, 422)
    with SessionLocal() as db:
        assert not db.query(Module).filter_by(library_id=library_id).count()
    product = _post(client, data)
    assert product["kind"] == "product" and product["products"] == [name]
    assert product["release"] == me and str(other) not in product["roles"]
    assert product["modules"] == ["通用"]
    w = _workspace(client, product)
    assert w["project"]["library_id"] == library_id
    assert not w["versions"] and not w["iterations"]
    assert name in w["product_groups"]["其他"]
    tree = client.get("/api/enterprise/features/tree", params={"library_id": library_id}).json()
    assert any(p["product"] == name for p in tree["products"])
    _post(client, data, 409)
    with SessionLocal() as db:
        assert db.query(Module).filter_by(library_id=library_id, name=name, parent_id=None).count() == 1
    assert client.get(URL, headers=outsider).json()["projects"] == []
    assert client.get(URL, params=dict(project_id=product["id"]), headers=outsider).status_code == 403
    row = _workspace(client, product, as_pm)["projects"][0]
    assert row["can_version"] and row["can_iteration"] and not row["can_manage"]
    row = _workspace(client, product, as_lead)["projects"][0]
    assert row["can_iteration"] and not row["can_version"]
    edit = dict(product, op="project_update", project_id=product["id"], modules=["订单"])
    _post(client, edit, 403, as_lead)
    for invalid in [dict(product="会员卡"), dict(title="改名成项目"), dict(kind="delivery"), dict(products=["会员卡"])]:
        _post(client, {**edit, **invalid}, 422)
    updated = _post(client, edit)
    assert updated["modules"] == ["订单"] and updated["library_id"] == library_id
    _post(client, edit, 409)


def test_delivery_projects_can_share_products_without_sharing_members_and_data(client):
    me = client.get(URL).json()["me"]
    pm, as_pm = member("portfolio_only_product")
    dev, as_dev = member("portfolio_only_delivery")
    delivery = _body(me, title="客户合同示例", product="会员卡", products=["会员卡","订单管理"],
                     customer="客户甲", scope="转赠", milestones="第 2 周", uat="验证撤销", private="no")
    delivery["roles"][str(dev)] = ["研发负责人"]
    for invalid in [dict(products=["不存在"]), dict(products=["订单管理", False]), dict(products="会员卡"),
                    dict(title="日常研发"), dict(customer=123), dict(uat="值" * 2001)]:
        _post(client, {**delivery, **invalid}, 422)
    project = _post(client, delivery)
    assert project["kind"] == "delivery" and project["products"] == ["会员卡","订单管理"]
    assert "private" not in project
    second = _post(client, dict(delivery, title="客户乙合同", products=["订单管理"]))
    assert second["products"] == project["products"]
    edit = _body(me, op="project_update", title="修订", product="会员卡", revision=project["revision"],
                 project_id=project["id"], roles=project["roles"])
    _post(client, dict(edit, kind="product"), 422)
    _post(client, dict(edit, products=["非法名称"]), 422)
    changed = _post(client, edit)
    for field in ["products", "customer", "scope", "milestones", "uat"]:
        assert changed[field] == project[field]
    product = _post(client, dict(op="product_create", product="会员卡", pm=pm, lead=me))
    assert "次卡" in product["modules"]
    _post(client, dict(op="version_create", title="V3", date="2027-03-10", project_id=product["id"],
                      revision=product["revision"]), headers=as_pm)
    assert [r["id"] for r in client.get(URL, headers=as_pm).json()["projects"]] == [product["id"]]
    assert client.get(URL, params={"project_id": product["id"]}, headers=as_dev).status_code == 403
    visible = client.get(URL, headers=as_dev).json()["projects"]
    assert {r["id"] for r in visible} == {project["id"], second["id"]}
    assert visible[0]["customer"] == "客户甲" and "scope" not in visible[0]
    assert not visible[0]["stats"]["planned_version"]
    updated = _post(client, dict(edit, revision=changed["revision"], products=[], uat="已通过"))
    assert updated["products"] == ["会员卡"] and updated["uat"] == "已通过"


def test_legacy_products_keep_history_and_show_scoped_metrics(client):
    me = client.get(URL).json()["me"]
    with SessionLocal() as db:
        old = rd.Project(product="旧产品", title="日常研发", settings={
            "roles": {str(me): ["产品"]}, "pm": me, "lead": me, "release": me, "modules": ["通用"]})
        db.add(old)
        db.flush()
        pid = old.id
        def entry(kind, status, **fields):
            db.add(rd.Entry(project_id=pid, kind=kind, fields=dict(status=status, **fields)))
        entry("versions", "已发布", title="V2.0", done_at="2027-01-01")
        entry("versions", "已发布", title="V1.0", done_at="2026-12-20")
        entry("versions", "计划中", title="V4.0", date="2027-06-10")
        entry("versions", "计划中", title="V3.0", date="2027-03-10")
        entry("iterations", "进行中", title="初次验收", start="2027-01-31", end="2027-02-09")
        entry("iterations", "进行中", title="开发", start="2027-01-29", end="2027-02-03")
        entry("iterations", "已完成", title="已结束", end="2027-02-01")
        for status in ["待拆分", "草稿", "开发中", "测试可启动", "测试中", "已验收", "已发布"]:
            entry("stories", status)
        entry("bugs", "待修复")
        entry("bugs", "已关闭")
        db.commit()
    w = _workspace(client, {"id": pid})
    assert w["project"]["kind"] == "product" and w["project"]["products"] == ["旧产品"]
    row = next(p for p in w["projects"] if p["id"] == pid)
    assert row["can_manage"] and row["kind"] == "product"
    stats = row["stats"]
    actual_iterations = [dict(id=i["id"], title=i["title"], start=i["start"], end=i["end"])
                         for i in w["iterations"] if i["status"] == "进行中"]
    actual_versions = [dict(id=i["id"], title=i["title"], date=i["date"])
                       for i in w["versions"] if i["status"] == "计划中"]
    assert stats.pop("active_iterations") == sorted(actual_iterations, key=lambda i: i["end"])
    assert stats.pop("planned_versions") == sorted(actual_versions, key=lambda i: i["date"])
    assert stats == dict(current_version="V2.0", planned_version="V3.0", iteration="开发",
        iteration_end="2027-02-03", planned_date="2027-03-10", pending=2, testing=1, bugs=1,
        members=1, iterations=2, planned=2)
    assert len(w["versions"]) == 4 and len(w["iterations"]) == 3


def test_explicit_catalog_and_new_name_guard_and_module_visibility(client):
    from app.models import Profile
    me = client.get(URL).json()["me"]
    pm, as_pm = member("portfolio_pm_only")
    with SessionLocal() as db:
        db.add(Profile(user_id=pm, jobs=["PM"]))
        lib = Library(name="产品研发目录联动")
        db.add(lib)
        db.commit()
        lid = lib.id
    data = dict(op="product_create", library_id=lid, product="支付发票管理", pm=pm, lead=me, from_catalog=True)
    _post(client, dict(data, from_catalog="false"), 422)
    _post(client, dict(data, product="目录已下架"), 422)
    _post(client, dict(data, product="订单管理系统", from_catalog=False), 409)
    _post(client, dict(data, product="box office agent", from_catalog=False), 409)
    product = _post(client, data)
    p = _workspace(client, product)["project"]
    assert p["product"] == "支付发票管理" and p["case_module_id"] > 0
    assert "case_module_id" not in _workspace(client, product, as_pm)["project"]
    with SessionLocal() as db:
        root = db.get(Module, p["case_module_id"])
        assert root.library_id == lid and root.parent_id is None and root.name == "支付发票管理"
        db.add(Module(name="内部QA模块", library_id=lid))
        db.delete(root)
        db.commit()
    assert _workspace(client, product)["project"]["case_module_id"] == 0
    _post(client, dict(data, product="内部qa模块", from_catalog=False), 409)
    with SessionLocal() as db:
        item = db.query(Module).filter_by(library_id=lid, name="内部QA模块").first()
        db.delete(item)
        db.commit()
    _post(client, dict(data, product="内部QA模块"), 422)
    extra = _post(client, dict(data, product="内部QA模块", from_catalog=False))
    assert _workspace(client, extra)["project"]["case_module_id"] > 0


def test_overview_is_lightweight_and_never_bypasses_detail_permissions(client):
    me = client.get(URL).json()["me"]
    pm, as_pm = member("portfolio_overview")
    mine = _post(client, dict(op="product_create", product="测试概览产品", pm=pm, lead=me))
    theirs = _post(client, _body(me, title="概览隐藏项目", product="测试概览产品"))
    _post(client, dict(op="version_create", title="V1", date="2027-04-02", project_id=mine["id"],
                      revision=mine["revision"]), headers=as_pm)
    params = {"overview": True}
    admin = client.get(URL, params=params).json()
    assert admin["project"] is None and not any(admin[k] for k in rd.KINDS)
    assert admin["users"] and admin["product_groups"] and not admin["plans"]
    summary = client.get(URL, headers=as_pm, params=params).json()
    assert summary["project"] is None and not any(summary[k] for k in rd.KINDS)
    assert not summary["users"] and not summary["plans"] and not summary["product_groups"]
    assert [r["id"] for r in summary["projects"]] == [mine["id"]]
    assert summary["projects"][0]["stats"]["planned_version"] == "V1"
    params["project_id"] = theirs["id"]
    assert client.get(URL, headers=as_pm, params=params).status_code == 403
    params["project_id"] = mine["id"]
    assert client.get(URL, headers=as_pm, params=params).json()["project"]["id"] == mine["id"]
    assert client.get(URL, headers=as_pm).json()["project"]["id"] == mine["id"]


def test_product_pair_assigns_all_initial_modules_and_can_transfer_release(client):
    me = client.get(URL).json()["me"]
    pm, as_pm = member("portfolio_pair_pm")
    dev, _ = member("portfolio_pair_dev")
    args = dict(op="product_create", product="商品系统", pm=pm, lead=dev, pair_lane="前端C",
                from_catalog=True, qa_map={}, release=dev, roles={str(pm): ["项目管理员"]})
    _post(client, args, 403, as_pm)
    for invalid in [dict(lead=pm), dict(pair_lane="发版"), dict(pair_lane=["后端"])]:
        _post(client, {**args, **invalid}, 422)
    product = _post(client, args)
    assert product["roles"] == {str(me): ["项目管理员"], str(pm): ["产品", "测试", "发版"],
                                str(dev): ["研发负责人", "前端C"]}
    assert len(product["modules"]) > 1
    assert product["qa_map"] == {module: pm for module in product["modules"]}
    assert product["release"] == pm
    first = _post(client, dict(op="version_create", project_id=product["id"], revision=product["revision"],
                               title="V1", date="2027-04-30"), headers=as_pm)
    assert first["assignee"] == pm
    workspace = _workspace(client, product)["project"]
    workspace["roles"][str(me)].append("发版")
    _post(client, dict(workspace, op="project_update", project_id=product["id"], release=me))
    state = _workspace(client, product)
    assert state["versions"][0]["assignee"] == me
    assert state["events"][-1]["target_id"] == first["id"]
    assert state["events"][-1]["note"] == f"#{pm} → #{me}"


def test_new_product_pair_uses_default_module_and_admin_can_be_one_of_the_pair(client):
    me = client.get(URL).json()["me"]
    dev, _ = member("portfolio_pair_new_dev")
    p = _post(client, dict(op="product_create", product="全新协作产品", pm=me, lead=dev, pair_lane="后端",
                           from_catalog=False))
    assert p["roles"] == {str(me): ["项目管理员", "产品", "测试", "发版"], str(dev): ["研发负责人", "后端"]}
    assert p["qa_map"] == {"通用": me}
