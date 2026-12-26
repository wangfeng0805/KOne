from test_core import client


def case_data():
    rules = [
        dict(environment="UAT", expected="沙盒"),
        dict(customer="春山", expected="客户规则"),
        dict(project="春山/商城", expected="项目规则"),
        dict(customer="春山", project="商城", environment="UAT", expected="商城沙盒"),
    ]
    return dict(title="按环境验证支付", projects=["*"], environments=["UAT", "生产"],
                steps=[dict(step="提交", expected="标准", expected_overrides=rules),
                       dict(step="检查", expected="完成")])


def test_preview_and_persistence(client):
    data = case_data()
    r = client.post('/api/cases', json=data)
    assert r.is_success, r.text
    url = '/api/cases/' + str(r.json()['id'])
    saved = client.get(url).json()
    assert saved["environments"] == data["environments"]
    assert saved["steps"][0]["expected"] == "标准"
    for customer, project, env, expected in [
        ("春山","商城","UAT","商城沙盒"), ("","春山/商城","UAT","商城沙盒"),
        ("","春山/商城","生产","项目规则"), ("春山","其他","UAT","客户规则"),
        ("远山","商城","UAT","沙盒"), ("","","","标准")]:
        payload = dict(data, customer=customer, project=project, environment=env)
        res = client.post('/api/cases/preview-expectations', json=payload)
        assert res.is_success, res.text
        first, second = res.json()["steps"]
        assert first["expected"] == expected and first["standard_expected"] == "标准"
        assert second["expected"] == "完成" and not second["matched_override"]
    assert client.get(url).json() == saved


def test_scope_validation(client):
    for invalid in [
        dict(expected="缺少条件"),
        dict(project="春山/商城", environment="UAT", expected="与组合条件重复"),
        dict(project="春山/商城", customer="远山", expected="客户冲突"),
        dict(environment="开发", expected="环境超出范围"),
        dict(environment="生产", expected="   "),
    ]:
        data = case_data()
        data["steps"][0]["expected_overrides"].append(invalid)
        for route in ("/api/cases", "/api/cases/preview-expectations"):
            assert client.post(route, json=data).status_code == 422, invalid
    assert client.post("/api/cases", json=dict(case_data(), projects=["春山/其他"])).status_code == 422
    data = case_data()
    data["steps"][0]["expected"] = ""
    assert client.post("/api/cases", json=data).status_code == 422


def test_filter_scope_and_export(client):
    from test_scope import _ids, _export
    a, b, c = [
        client.post("/api/cases", json=dict(data, tags=["环境筛选专项"])).json()["id"]
        for data in (case_data(), dict(title="全环境支付"), dict(title="开发支付", environments=["开发"]))
    ]
    params = dict(environment="UAT", tags=["环境筛选专项"])
    assert _ids(client.get("/api/cases", params=params)) == {a, b}
    assert set(_export(client.get("/api/cases/export", params=params))) == {a, b}
    assert _ids(client.post("/api/search", json=dict(mode="exact", query="支付", filters=params))) == {a, b}
    assert _ids(client.get("/api/cases", params=dict(params, environment="开发"))) == {b, c}
    options = client.get("/api/libraries/1/scope").json()
    assert set(options["environments"]) >= {"UAT", "生产", "开发"}
    assert "春山" in options["customers"] and "春山/商城" in options["projects"]


def test_revision_and_legacy_edit(client):
    data = case_data()
    url = "/api/cases/" + str(client.post("/api/cases", json=data).json()["id"])
    original = client.get(url).json()
    second, first = reversed(original["steps"])
    rules = first.pop("expected_overrides")
    first["step"] = "改为异步提交"
    assert client.put(url, json=dict(title=data["title"], steps=[second, first])).is_success
    edited = client.get(url).json()
    assert edited["steps"][1]["expected_overrides"] == rules
    assert edited["environments"] == data["environments"]
    assert client.put(url, json=dict(title=data["title"], environments=["生产"])).status_code == 422
    first["expected_overrides"] = []
    assert client.put(url, json=dict(title=data["title"], steps=[second, first], environments=[])).is_success
    cleared = client.get(url).json()
    assert not cleared["steps"][1].get("expected_overrides")
    assert client.post(url + "/restore", json=dict(revision=2, expected_revision=cleared["revision"])).is_success
    restored = client.get(url).json()
    assert restored["environments"] == data["environments"] and restored["steps"] == edited["steps"]
    assert client.post(url + "/restore", json=dict(revision=cleared["revision"], expected_revision=restored["revision"])).is_success
    assert client.get(url).json()["steps"] == cleared["steps"]
