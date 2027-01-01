"""Native Ollama chat at a fixed loopback endpoint. Never inherit cloud headers or proxies."""
import json
from threading import Lock
from types import SimpleNamespace as NS
from uuid import uuid4

import httpx
from fastapi import HTTPException

from ..config import settings

_URL = "http://127.0.0.1:11434/api"
_slot = Lock()  # One 27B inference at a time on the shared Mac.
LOCAL_ONLY = object()


class LocalModelError(RuntimeError):
    def __init__(self, message, *, usage=None):
        self.usage = usage
        super().__init__(message)


def available():
    return bool(settings.LOCAL_CHAT_MODEL and settings.LOCAL_CHAT_MODEL in (installed() or []))


def installed():
    if not settings.LOCAL_CHAT_MODEL:
        return None
    try:
        r = httpx.get(_URL + "/tags", timeout=2, trust_env=False)
        r.raise_for_status()
        return [m["name"] for m in r.json()["models"] if not m.get("remote_host") and not m.get("remote_model")
                and isinstance(m.get("name"), str) and "cloud" not in m["name"].lower()]
    except (httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError):
        return None


def _send(payload):
    # Local model tags only. Explicitly disallow Ollama's hosted cloud variants.
    if not payload["model"] or "cloud" in payload["model"].lower():
        raise LocalModelError("请在本机安装并配置千问模型")
    with _slot:
        r = httpx.post(_URL + "/chat", json=payload, timeout=httpx.Timeout(
            settings.LOCAL_CHAT_TIMEOUT, connect=3), trust_env=False)
        r.raise_for_status()
        return r.json()


def _stream(payload, preview):
    from ..ai_platform import interactive
    session = interactive.current()
    if not payload["model"] or "cloud" in payload["model"].lower():
        raise LocalModelError("请在本机安装并配置千问模型")
    while not _slot.acquire(timeout=0.2):
        interactive.check()
    try:
        interactive.check()
        with httpx.stream("POST", _URL + "/chat", json={**payload, "stream": True},
                          timeout=httpx.Timeout(min(settings.LOCAL_CHAT_TIMEOUT, interactive.TIMEOUT), connect=3),
                          trust_env=False) as response:
            response.raise_for_status()
            session.close = response.close
            for line in response.iter_lines():
                interactive.check()
                if not line:
                    continue
                chunk = json.loads(line)
                preview.add(chunk["message"].get("content"))
                if chunk.get("done"):
                    chunk["message"]["content"] = preview.text
                    return chunk
        raise HTTPException(502, "本地模型连接中断，请重试。")
    except httpx.TimeoutException:
        raise HTTPException(504, "本地模型等待超时，请重试。") from None
    finally:
        session.close = None
        _slot.release()


def _messages(messages):
    out, names = [], {}
    for m in messages:
        content = m.get("content") or ""
        item = dict(role=m["role"], content=content)
        if isinstance(content, list):
            item["content"] = "\n".join(part["text"] for part in content if part["type"] == "text")
            item["images"] = [part["image_url"]["url"].split(";base64,", 1)[1]
                              for part in content if part["type"] == "image_url"]
        if m.get("tool_calls"):
            item["tool_calls"] = []
            for call in m["tool_calls"]:
                fn = call["function"]
                names[call["id"]] = fn["name"]
                item["tool_calls"].append(dict(function=dict(name=fn["name"], arguments=json.loads(fn["arguments"]))))
        if m.get("tool_call_id"):
            item["tool_name"] = names[m["tool_call_id"]]
        out.append(item)
    return out


def complete(*, model, messages, max_tokens=4096, tools=None, response_format=None, temperature=0, **unused):
    from ..ai_platform.request_budget import estimate
    budget = unused.get("_budget") or estimate("local", model, dict(
        messages=messages, tools=tools, response_format=response_format, max_tokens=max_tokens,
        max_completion_tokens=unused.get("max_completion_tokens")))
    if not budget.fits:
        raise LocalModelError("本地模型上下文不足，请分段处理资料或缩短输入")
    converted = _messages(messages)
    payload = dict(model=model, messages=converted, stream=False, think=False, truncate=False,
                   options=dict(num_ctx=budget.window, num_predict=budget.output_reserve, temperature=temperature))
    if tools:
        payload["tools"] = tools
    if response_format:
        payload["format"] = "json"
    usage = None
    try:
        data = _stream(payload, unused["preview"]) if unused.get("preview") else _send(payload)
        usage = NS(prompt_tokens=data.get("prompt_eval_count"), completion_tokens=data.get("eval_count"))
        msg = data["message"]
        calls = [NS(id="call_" + uuid4().hex, function=NS(name=c["function"]["name"],
                 arguments=json.dumps(c["function"]["arguments"], ensure_ascii=False)))
                 for c in msg.get("tool_calls") or []]
        content = msg.get("content") or ""
        if data.get("done_reason") == "length" or not (content.strip() or calls):
            raise LocalModelError("本地模型返回内容不完整，请缩小范围后重试", usage=usage)
        if response_format and not isinstance(json.loads(content), dict):
            raise LocalModelError("本地模型返回格式不符合要求", usage=usage)
        message = NS(content=content, tool_calls=calls)
        return NS(model=model, choices=[NS(message=message, finish_reason="tool_calls" if calls else "stop")],
                  usage=usage)
    except (LocalModelError, HTTPException):
        raise
    except Exception:
        raise LocalModelError("本地模型调用失败，请检查 Ollama 和千问模型是否就绪", usage=usage) from None
