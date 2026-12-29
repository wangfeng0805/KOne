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
from ..services import enterprise, llm, user_memory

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


def ask(db, user, question, conversation, *, standard_only=False, progress=None, **scope):
    if standard_only:
        # 学习和完整产品问答即使都选全部空间，也不能共用对话或检索范围。
        scope = {"space_id": "*", "standard_only": True}
    previous = _context(user.id, conversation, scope)
    if progress:
        progress("scope", "已确认标准产品知识范围" if standard_only else "已确认知识空间和查询范围")
    key = conversation or uuid4().hex
    query = " ".join([question, *reversed(previous)])[:2000]
    if progress:
        progress("retrieve", "检索已授权的产品知识")
    hits = enterprise.retrieve(db, user.username, None, query, **scope, limit=5)
    ids = [h["id"] for h in hits]
    sources = enterprise.resolve(db, user.username, None, ids, **scope)
    if progress:
        progress("evidence", f"找到 {len(sources)} 条相关依据" if sources else "未找到匹配的授权资料")
    answer, mode = "没有匹配的已授权资料，请调整范围或补充关键词。", "empty"
    if standard_only:
        answer = "没有匹配的标准产品资料，请补充产品名称或业务关键词。"
        recalled_memories, mem_block = [], ""
    else:
        recalled_memories, mem_block = user_memory.recall_for_prompt(
            db, user.id, question, product=scope.get("product", "")
        )
    if sources:
        mode, answer = "extract", "以下为相关原文，请核对项目、版本和适用范围。"
        evidence = [{"index":i,"title":s["title"],"project":s["project"],
                     "product":s["product"],"version":s["version"],"text":s["text"][:1800]}
                    for i,s in enumerate(sources,1)]
        sys_msg = prompt("product.answer")[0] + "\n" + role_context(db, user)
        if mem_block:
            sys_msg += "\n" + mem_block
        db.commit()  # release the read transaction during the model call
        try:
            client = llm.scene_client(llm.chat_client(), "product.answer")
            if client:
                if progress:
                    progress("generate", "根据检索到的依据整理回答")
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
        if progress:
            progress("verify", "复核引用版本和访问权限")
        db.expire_all()
        from .registry import visible
        current = enterprise.resolve(db, user.username, None, ids, **scope)
        allowed = enterprise.can_learn(db, user) if standard_only else "product" in visible(db, user)
        if not allowed or current != sources:
            raise HTTPException(409, "资料或授权已变化，请重新提问")
    with _lock:
        _history[key] = (monotonic()+1800, user.id, scope, (previous+[question])[-4:], current_mode())
        _history.move_to_end(key)
        while len(_history)>512:
            _history.popitem(last=False)
    if mode == "model" and answer and not standard_only:
        user_memory.record_from_turn_async(user.id, question, answer, product=scope.get("product", ""))
    return dict(conversation=key, mode=mode, answer=answer, sources=sources, memories_used=len(recalled_memories))
