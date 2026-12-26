"""Execution evidence outlives a plan or reference. Version filters match report rows."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, event, inspect

from app import db
from app.models import TestCase as Case
from test_core import client
from test_plans_and_reviews import _create_case, isolate_testing_governance


def _plan(client, name, cases, **kwargs):
    response = client.post("/api/test-plans", json=dict(name=name, case_ids=cases, **kwargs))
    assert response.is_success, response.text
    return "/api/test-plans/" + str(response.json()["id"])


def test_remove_rebind_and_delete_keep_execution_evidence_and_activity(client):
    case = _create_case(client, "复测执行证据", version="V5")
    with db.SessionLocal() as session:
        session.get(Case, case).created_at = datetime.now() - timedelta(days=120)
        session.commit()
    path = _plan(client, "首轮回归", [case], environment="UAT")
    payload = {"exec_status": "failed", "actual_result": "保留现场", "bug_ids": "BUG-12"}
    assert client.put(f"{path}/cases/{case}/execute", json=payload).is_success
    assert client.patch(path, json={"name": "次轮回归", "version": "V6"}).is_success
    assert client.post(path + "/cases/remove", json={"case_ids": [case]}).json()["removed"] == 1

    def history():
        return client.get(f"/api/cases/{case}/governance").json()

    def summary():
        return client.get("/api/cases", params={"kw": "复测执行证据"}).json()["items"][0]["exec_summary"]

    def stale(minimum):
        return client.get("/api/case-governance/stale", params={
            "q": "复测执行证据", "inactive_days": 90, "min_executions": minimum,
        }).json()["items"]

    assert not history()["plans"] and len(history()["logs"]) == 1
    first = history()["logs"][0]
    assert first["reference_removed"] and not first["plan_removed"]
    assert first["plan_name"] == "首轮回归" and first["version"] == "V5"
    assert first["actual_result"] == "保留现场" and first["bug_ids"] == "BUG-12"
    assert first["expectation_snapshot"]["environment"] == "UAT"
    assert summary()["execution_count"] == 1 and summary()["plan_count"] == 0
    assert not stale(1)
    assert stale(2)[0]["recent_execution_count"] == 1
    assert stale(2)[0]["reasons"][0]["code"] == "low_frequency"

    assert client.patch(path, json={"environment": "生产"}).is_success
    assert client.post(path + "/cases", json={"case_ids": [case]}).json()["added"] == 1
    row = client.get(path).json()["items"][0]
    assert not row["last_expectation"] and row["exec_status"] == "unexecuted"
    assert not row["execution_count"] and not row["bug_ids"]
    assert client.post(path + "/cases/batch", json={"case_ids": [case], "exec_status": "passed"}).is_success
    assert client.get(path).json()["items"][0]["last_expectation"]["environment"] == "生产"
    assert summary()["execution_count"] == 2 and summary()["plan_count"] == 1
    assert client.delete(path).is_success
    assert client.get(path).status_code == 404
    logs = history()["logs"]
    assert [(row["plan_name"], row["version"]) for row in logs] == [("次轮回归", "V6"), ("首轮回归", "V5")]
    assert all(row["plan_removed"] and row["reference_removed"] for row in logs)
    assert not history()["plans"] and not stale(2)
    assert summary()["execution_count"] == 2 and summary()["plan_count"] == 0
    assert summary()["last_executed_at"] == logs[0]["executed_at"]


def test_version_options_and_filters_match_effective_version_per_reference(client):
    v5 = _create_case(client, "回退用例版本", version="V5")
    v6 = _create_case(client, "混用不同版本", version="V6")
    blank = _create_case(client, "未指定归组", version="")
    hidden = _create_case(client, "计划版本优先", version="隐藏版本")
    path = _plan(client, "无目标版本", [v5, v6, blank])
    _plan(client, "有目标版本", [v5, hidden], version="V7")
    assert client.put(f"{path}/cases/{v5}/execute", json={"exec_status": "passed"}).is_success

    def stats(**params):
        return client.get("/api/test-plans/stats", params=params).json()

    data = stats()
    assert {"V5", "V6", "V7", "未指定版本"} <= set(data["versions"])
    assert "隐藏版本" not in data["versions"]
    for version, count in [("V5", 1), ("V6", 1), ("V7", 2), ("未指定版本", 1)]:
        filtered = stats(version=version)
        assert filtered["summary"]["total"] == count
        assert filtered["by_version"] == [row for row in data["by_version"] if row["version"] == version]
        for key in ("by_module", "by_executor"):
            assert sum(row["total"] for row in filtered[key]) == count
    assert stats(version="V5")["summary"]["passed"] == 1
    assert stats(plan_id=path.split("/")[-1], version="V7")["summary"]["total"] == 0


@pytest.fixture
def legacy_engine(monkeypatch):
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        conn.exec_driver_sql("CREATE TABLE test_plans (id INTEGER PRIMARY KEY, name TEXT, version TEXT)")
        conn.exec_driver_sql("CREATE TABLE test_cases (id INTEGER PRIMARY KEY, version TEXT)")
        conn.exec_driver_sql("""CREATE TABLE test_plan_cases (
            id INTEGER PRIMARY KEY, plan_id INTEGER REFERENCES test_plans(id) ON DELETE CASCADE)""")
        conn.exec_driver_sql("""CREATE TABLE test_execution_logs (
            id INTEGER PRIMARY KEY,
            plan_id INTEGER NOT NULL REFERENCES test_plans(id) ON DELETE CASCADE,
            plan_case_id INTEGER NOT NULL REFERENCES test_plan_cases(id) ON DELETE CASCADE,
            case_id INTEGER NOT NULL REFERENCES test_cases(id) ON DELETE CASCADE,
            case_revision INTEGER NOT NULL, exec_status VARCHAR(24) NOT NULL,
            actual_result TEXT NOT NULL, bug_ids VARCHAR(256) NOT NULL, executed_by VARCHAR(64) NOT NULL,
            executed_at DATETIME NOT NULL)""")
        conn.exec_driver_sql("CREATE INDEX ix_test_execution_logs_case_id ON test_execution_logs(case_id)")
        conn.exec_driver_sql("INSERT INTO test_plans VALUES(7,'原计划','')")
        conn.exec_driver_sql("INSERT INTO test_cases VALUES(1,'V4')")
        conn.exec_driver_sql("INSERT INTO test_plan_cases VALUES(2,7)")
        conn.exec_driver_sql("""INSERT INTO test_execution_logs
            VALUES(1,7,2,1,3,'passed','原现场','','tester','2026-12-01 12:00:00')""")
    monkeypatch.setattr(db, "engine", engine)
    yield engine
    engine.dispose()


@pytest.mark.parametrize("remove", ["DELETE FROM test_plan_cases", "DELETE FROM test_plans"])
def test_upgrade_existing_execution_logs_is_repeatable_and_keeps_evidence(legacy_engine, remove):
    engine = legacy_engine
    db.ensure_schema()
    with engine.begin() as conn:
        conn.exec_driver_sql(remove)
        assert conn.exec_driver_sql("SELECT actual_result FROM test_execution_logs").scalar() == "原现场"
    db.ensure_schema()
    with engine.connect() as conn:
        row = conn.exec_driver_sql("SELECT * FROM test_execution_logs").mappings().one()
        assert row["plan_case_id"] is None
        assert (row["plan_id"] is None) == ("DELETE FROM test_plans" == remove)
        assert row["plan_name"] == "原计划" and row["version"] == "V4"
        assert row["expectation_snapshot"] == "{}"
        assert not conn.exec_driver_sql("PRAGMA foreign_key_check").all()
        assert "ix_test_execution_logs_case_id" in {ix["name"] for ix in inspect(conn).get_indexes("test_execution_logs")}


def test_failed_sqlite_upgrade_keeps_original_data_and_constraints(legacy_engine):
    @event.listens_for(legacy_engine, "before_cursor_execute")
    def interrupt_copy(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("DROP TABLE test_execution_logs_old"):
            raise RuntimeError("simulated migration interruption")

    with pytest.raises(RuntimeError, match="simulated migration interruption"):
        db.ensure_schema()
    with legacy_engine.connect() as conn:
        assert not inspect(conn).has_table("test_execution_logs_old")
        row = conn.exec_driver_sql("SELECT * FROM test_execution_logs").mappings().one()
        assert "source_plan_id" not in row
        assert row["actual_result"] == "原现场" and row["plan_case_id"] == 2
        assert {fk.on_delete for fk in conn.exec_driver_sql("PRAGMA foreign_key_list(test_execution_logs)")} == {"CASCADE"}
