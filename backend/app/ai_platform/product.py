"""Read-only answers. Context holds questions only, never old answers or excerpts."""
import json
import re
from collections import OrderedDict
from threading import Lock
from time import monotonic
from uuid import uuid4

from fastapi import HTTPException

from . import gateway
from .model_mode import current_mode
from .registry import prompt, role_context
from ..models import Space
from ..services import business_rules, enterprise, llm, user_memory

_history = OrderedDict()
_lock = Lock()


def _context(actor, key, scope):
    with _lock:
        now = monotonic()
        while _history and next(iter(_history.values()))[0] < now:
            _history.popitem(last=False)
        if not key:
            return []
        item = _history.get(key)
        if not item or item[1:3] != (actor, scope):
            raise HTTPException(404, "对话已结束或范围有变，请新建对话")
        return item[3] if item[4] == current_mode() else []


def ask(db, user, question, conversation, **scope):
    previous = _context(user.id, conversation, scope)
    key = conversation or uuid4().hex
    query = " ".join([question, *reversed(previous)])[:2000]
    doc_scope = dict(scope)
    environment = doc_scope.pop("environment", "")
    rules_only = bool(environment or scope.get("knowledge_type") == "已上线规则")

    def read_rules():
        sid = scope.get("space_id")
        if (not sid or sid == "*" or not scope.get("product") or scope.get("domain")
                or scope.get("knowledge_type") not in ("", None, "已上线规则")):
            return []
        space = db.get(Space, sid)
        if not space:
            return []
        return business_rules.evidence(db, space.legacy_library, query,
            product=scope["product"], module=scope.get("module", ""), project=scope.get("project", ""),
            version=scope.get("version", ""), environment=environment)

    rules = read_rules()
    # Regular documents cannot prove that a policy is live in the selected environment.
    hits = [] if rules or rules_only else enterprise.retrieve(db, user.username, None, query, **doc_scope, limit=5)
    ids = [h["id"] for h in hits]
    sources = rules + enterprise.resolve(db, user.username, None, ids, **doc_scope)
    answer, mode = "没有匹配的已授权资料，请调整范围或补充关键词。", "empty"
    # A governed rule must never be reconstructed from personal conversation
    # history, or persist there after its grant is revoked.
    recalled_memories, mem_block = [], ""
    if not rules and not rules_only:
        recalled_memories, mem_block = user_memory.recall_for_prompt(
            db, user.id, question, product=scope.get("product", "")
        )
    if sources:
        mode, answer = "extract", "以下为相关原文，请核对项目、版本和适用范围。"
        evidence = [{"index":i,"title":s["title"],"project":s["project"],
                     "product":s["product"],"version":s["version"],"module":s.get("module", ""),
                     "environment":s.get("environment", ""),"text":s["text"][:1800]}
                    for i,s in enumerate(sources,1)]
        sys_msg = prompt("product.answer")[0] + "\n" + role_context(db, user)
        if mem_block:
            sys_msg += "\n" + mem_block
        if read_rules() != rules:
            raise HTTPException(409, "业务规则已变化，请重新提问")
        db.commit()  # release the read transaction during the model call
        try:
            client = llm.chat_client()
            if client:
                with gateway.track(user.username, key):
                    response = gateway.complete(client, "product.answer",
                        citations=[s["id"] for s in sources], temperature=0, max_tokens=1200,
                        messages=[{"role":"system", "content":sys_msg},
                                  {"role":"user", "content":json.dumps(dict(previous_questions=previous,
                                    question=question, evidence=evidence),ensure_ascii=False)}])
                text = response.choices[0].message.content.strip()
                refs = re.findall(r"\[(\d+)\]",text)
                if refs and all(1 <= int(r) <= len(sources) for r in refs):
                    mode, answer = "model", text
        except Exception:
            mode = "extract"
        db.expire_all()
        from .registry import visible
        current = read_rules() + enterprise.resolve(db, user.username, None, ids, **doc_scope)
        if "product" not in visible(db,user) or current != sources:
            raise HTTPException(409, "资料或授权已变化，请重新提问")
    with _lock:
        _history[key] = (monotonic()+1800, user.id, scope, (previous+[question])[-4:], current_mode())
        _history.move_to_end(key)
        while len(_history)>512:
            _history.popitem(last=False)
    if mode == "model" and answer and not rules:
        user_memory.record_from_turn_async(user.id, question, answer, product=scope.get("product", ""))
    return dict(conversation=key, mode=mode, answer=answer, sources=sources, memories_used=len(recalled_memories))
