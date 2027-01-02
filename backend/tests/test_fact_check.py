from app.models import Attachment
from app.services import resolution, self_review, enterprise, matrix, coverage
from test_resolution import job, stored, model, question
import pytest
from fastapi import HTTPException


def test_legacy_window_and_empty_verify(stored, job):
    _, db = stored
    att = db.get(Attachment, 1)
    att.source_type = 'zentao_story'
    body = "配置端口 587"
    att.extracted_text = body + "\n\n## 验收标准\n（空）"
    assert coverage._sources(db, job.owner, [1], {}, "")[1][1] == body
    old = dict(source=f"{att.filename} · 字符 1–{len(body)+2} · 第 1 行 · {body}")
    assert self_review._sentence(old, lambda: resolution._documents(db, job)) == body


@pytest.mark.parametrize("grant,expired,kind,allowed", [
    (False, False, "PRD", False), (True, False, "PRD", True),
    (True, True, "PRD", False), (True, False, "代码片段", True)])
def test_preflight_knowledge(stored, job, monkeypatch, grant, expired, kind, allowed):
    _, db = stored
    job.state['delegation']['sources'] = ['knowledge'] if grant else []
    calls = []
    hit = dict(id="prod.42", knowledge_type=kind, revision="1", text="邮件配置按环境自动选择")
    def retrieve(db, owner, library, query, **kwargs):
        assert owner == "qa" and library == 1 and kwargs['product']=='图库' and kwargs['for_model']
        calls.append(query)
        return [hit]
    active = iter([[hit], [] if expired else [hit]])
    monkeypatch.setattr(enterprise, 'retrieve', retrieve)
    monkeypatch.setattr(enterprise, 'resolve', lambda *a, **kw: next(active))
    card = question()
    card['questions'][0].update(question='邮件配置如何选择环境？', options=['自动选择','手动选择'])
    model(monkeypatch, dict(id='q1', answer='自动选择', source='rule:prod.42', quote=hit['text']))
    answers = resolution.questions(db, job, card)
    assert bool(answers) == allowed
    assert bool(calls) == grant
    assert card['verification']['code'] == int(kind=='代码片段')
    if allowed:
        assert card['answer_rules']=={'q1':'prod.42'}
        assert hit['text'] not in str(card)
        monkeypatch.setattr(enterprise, 'resolve', lambda *a, **kw: [])
        job.state["decision_rules"]=['prod.42']
        with pytest.raises(HTTPException):
            matrix.attach_context(db, job, [])


def test_config_unique_field_no_model_guess(stored, job, monkeypatch):
    _, db = stored
    a = db.get(Attachment, 1)
    a.extracted_text = "[正文图片1 识别文字]\n1. SMTP server hostname and port\nPort: 587\nEncryption Method: STARTTLS\nSecret ID: 999"
    card = question()
    card['questions'][0].update(question='Port 是多少？', options=['587','25'])
    model(monkeypatch)
    # Old unmasked sources stop here. The fresh import still preserves the port.
    with pytest.raises(HTTPException) as blocked:
        resolution.questions(db, job, card)
    assert blocked.value.status_code == 409 and "999" not in blocked.value.detail
    from app.ai_platform.credentials import redact_credentials
    a.extracted_text = redact_credentials(a.extracted_text)
    assert resolution.questions(db, job, card)[0]["answer"] == '587'
    assert card["verification"]["images"] == 1
    assert "999" not in str(card)
    a.extracted_text += '\nPort: 25'
    assert not resolution.questions(db, job, card)


def test_code_cannot_decide_policy(stored, job, monkeypatch):
    _, db = stored
    job.state['delegation']['sources']=['knowledge']
    hit = dict(id="snippet", knowledge_type="代码片段", revision="1", text="会员支付采用免费方案")
    monkeypatch.setattr(enterprise, 'retrieve', lambda *a, **kw: [hit])
    monkeypatch.setattr(enterprise, 'resolve', lambda *a, **kw: [hit])
    card = question()
    card['questions'][0].update(question='会员支付采用哪种方案？', options=['免费方案','付费方案'])
    model(monkeypatch, dict(id='q1', answer='免费方案', source='rule:snippet', quote=hit['text']))
    assert not resolution.questions(db, job, card)


def test_without_questions_still_reports_sources(stored, job, monkeypatch):
    _, db = stored
    db.get(Attachment, 1).extracted_text = "[正文图片1 识别文字]\nPort: 587"
    model(monkeypatch)
    card = question()
    card['questions'] = []
    from app.services import delegation
    action, _ = delegation.next_action(db, job, card)
    assert action and card['verified_facts'][0]['answer']=='587'


def test_reopen_preserves_unrelated_decision(job):
    from app.services import jobs
    card = dict(questions=[dict(id='q', question="A"), dict(id='r', question="B")],
                _submitted=True, _answers={'q':'1','r':'2'}, answer_rules={'q':'rule'},
                auto_decisions=[dict(subject="A"),dict(subject="B")])
    job.state.update(confirmed={'answers':[]}, decision_rules=['rule'], generated=['draft'])
    jobs.reopen_decision(job, card)
    assert card["_answers"]=={'r':'2'} and card['pending_ids']==['q']
    assert not card['_submitted'] and card['auto_decisions']==[dict(subject="B")]
    assert all(k not in job.state for k in ('confirmed','generated','decision_rules'))


def test_ocr_host_must_be_verified():
    text = "标题\n[正文图片1 识别文字]\nSMTP Hostname: smtp.examp1e.test\nPort: 587"
    assert coverage._unverified_address(text, "smtp.examp1e.test")
    assert not coverage._unverified_address(text, "Port: 587")
    assert not coverage._unverified_address("smtp.example.test", "smtp.example.test")


def test_review_snapshot_ocr_addresses_cannot_be_copied_to_other_fields():
    docs = {
        "doc:1": dict(title="Figma《配置》节点 1", text="主机为 smtp.exampl3.test"),
        "doc:2": dict(title="技术设计", text="配置文件 host.example.test"),
    }
    assert resolution.ocr_addresses(docs) == {"smtp.exampl3.test"}


def test_no_automatic_hostname_from_scope_or_fallback(stored, job, monkeypatch):
    _, db = stored
    a = db.get(Attachment, 1)
    a.extracted_text = "[正文图片1 识别文字]\nSMTP Hostname: smtp.examp1e.test"
    calls = model(monkeypatch)
    card = dict(items=[dict(id='T01', point="核对 smtp.examp1e.test", source='确认范围',
                           selected=True, action="新增")])
    resolution.points(db,job,card)
    assert card["pending_ids"]==["T01"] and not card["items"][0]["selected"] and calls==[]


@pytest.mark.parametrize("marker", ["[正文图片1 识别文字]", "[文档图片2 识别文字]",
                                    "【UI图文字识别】", "## 文档内嵌 UI 图文字识别"])
def test_resolution_masks_address_before_matching_and_model(stored, job, monkeypatch, marker):
    _, db = stored
    a = db.get(Attachment, 1)
    host = "smtp.examp1e.test"
    a.extracted_text = f"上传规则。\n{marker}\n主机地址 {host}\nPort: 587"
    calls = model(monkeypatch)
    card = question(dict(id="q2", question="主机地址是什么？", options=[host, "其他"]))
    assert not resolution.questions(db, job, card)
    assert len(calls) == 1 and host not in str(calls).lower()
    assert "587" in str(calls) and "待核原图" in str(calls)
    assert all(item["id"] != "q2" for item in calls[0]["items"])
    assert host in a.extracted_text and "q2" in card["pending_ids"]


def test_mask_ocr_only_when_generating(stored, job):
    from app.agent.loop import _build_attachments_prompt
    _, db = stored
    a = db.get(Attachment, 1)
    a.extracted_text = "正文 host.example.test\n[正文图片1 识别文字]\n主机为smtp.examp1e.test，端口 587"
    before = _build_attachments_prompt(db, [1])[0]
    after = _build_attachments_prompt(db, [1], generating=True)[0]
    assert 'smtp.examp1e.test' in before and 'smtp.examp1e.test' not in after
    assert 'host.example.test' in after and '587' in after and '待核原图' in after
    assert 'smtp.examp1e.test' in a.extracted_text


def test_pin_image_answer_to_numbered_question():
    body = "说明\n[正文图片1 识别文字]\n1. SMTP host\nhost.example.test\n2. Is SMTP AUTH\navailable for the mailbox?\nConfirm enabled"
    def sentence(text):
        return self_review._sentence(dict(source='文档 · 第 7 行 · Confirm enabled'),
                                     lambda: {1:dict(title='文档', text=text)})
    assert sentence(body) == "2. Is SMTP AUTH available for the mailbox?\nConfirm enabled"
    for boundary in ["[正文图片2 识别文字]", "Host: value", "", "mail.server.example"]:
        assert sentence(body.replace("available for the mailbox?", boundary)) == 'Confirm enabled'
    assert sentence(body.replace("[正文图片1 识别文字]", "其他资料")) == "Confirm enabled"
