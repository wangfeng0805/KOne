import pytest
from test_core import client
from app.db import SessionLocal
from app.models import User


@pytest.mark.parametrize("jobs,expected", [
    (["QA"],{"kasiqa"}), (["PM"],{"product"}), (["BA"],{"product"}),
    (["DEV"],{"development"}), (["PROJECT_MANAGER"],{"project"}),
    (["DEVOPS"],{"devops"}), (["OPERATOR"],{"operation"}), (["SUPPORT"],{"customer"}),
    (["QA","DEV","PM"],{"product","kasiqa","development"}),
])
def test_role(client,jobs,expected):
    payload=dict(username="role_"+"_".join(jobs),password="testonly55",jobs=jobs)
    res=client.post("/api/users",json=payload)
    assert res.is_success,res.text
    actor=res.json()
    assert set(actor["jobs"])==set(jobs)
    data=client.post("/api/auth/login",json=payload).json()
    auth={"Authorization":"Bearer "+data["token"]}
    assert set(data["user"]["agents"])==expected
    assert set(client.get("/api/platform",headers=auth).json()["agents"])==expected
    assert client.get("/api/cases",headers=auth).status_code==(200 if "QA" in jobs else 403)
    assert client.post("/api/platform/product",headers=auth,json={"space_id":"missing","question":"?"}).status_code==(404 if "product" in expected else 403)
    url="/api/platform/jobs"
    change=dict(user_id=actor["id"],jobs=["PROJECT_MANAGER"])
    assert client.put(url,json=change,headers=auth).status_code==403
    assert client.put(url,json=change).status_code==200
    assert client.get("/api/cases",headers=auth).status_code==403
    assert list(client.get("/api/auth/me",headers=auth).json()["agents"])==["project"]
    with SessionLocal() as db:
        db.delete(db.get(User,actor["id"]))
        db.commit()


def test_reject_bad_roles(client):
    for jobs in [[],["admin"],["QA","bogus"]]:
        assert client.post("/api/users",json=dict(username="badrole",password="testonly55",jobs=jobs)).status_code==422
