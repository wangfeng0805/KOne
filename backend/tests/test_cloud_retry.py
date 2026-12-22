from types import SimpleNamespace
from contextlib import nullcontext
import socket
import pytest
from app.ai_platform import gateway as g
from app.services import llm


def test_cloud_retry(monkeypatch):
    delays, notices, calls = [], [], []
    monkeypatch.setattr(g, "sleep", delays.append)
    def create(**kwargs):
        calls.append(kwargs["model"])
        if len(calls)<4:
            raise socket.gaierror("secret")
        return "done"
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(llm,"cloud_client",lambda *args:nullcontext(client))
    monkeypatch.setattr(g,"current_mode",lambda:"cloud")
    monkeypatch.setattr(g.model_settings,"routes",lambda *a:["cloud:test"])
    monkeypatch.setattr(g.model_settings,"chat_provider",lambda:"cloud")
    with g.job_retries(notices.append):
        assert g.complete(g.MANAGED,"kasiqa.generate")=="done"
    assert delays==[3,10,30] and len(calls)==4
    assert "DNS" in str(notices) and "secret" not in str(notices)


@pytest.mark.parametrize("status,code,retry",[(429,"限流",True),(403,"权限",False),(503,"服务",True),(400,"请求",False)])
def test_classification(status,code,retry):
    cause=Exception("private")
    cause.status_code=status
    error=g.CloudFailure(cause,0)
    assert code in str(error) and error.retryable==retry and "private" not in str(error)
