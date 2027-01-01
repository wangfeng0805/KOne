"""One isolated, tool-free JSON answer. A missing result never authorizes a decision."""
import json
import logging
from typing import Literal

from fastapi import HTTPException

from ..ai_platform import gateway, registry, tracing
from . import llm
from .turn_guard import StaleTurn

log = logging.getLogger(__name__)


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate result field")
        result[key] = value
    return result


def _invalid_number(value):
    raise ValueError("invalid result number")


def ask(task: Literal["resolve", "review", "repair"], payload: dict) -> dict | None:
    if task not in ("resolve", "review", "repair"):
        raise ValueError("Unknown QA task")
    key = f"kasiqa.{task}"
    try:
        client = llm.scene_client(llm.chat_client(), key)
        if not client:
            tracing.warning("模型不可用", task=task)
            return None
        response = gateway.complete(
            client, key, temperature=0, max_tokens=4096, response_format={"type": "json_object"},
            messages=[{"role": "system", "content": registry.prompt(key)[0]},
                      {"role": "user", "content": json.dumps(payload, ensure_ascii=False, allow_nan=False)}],
        )
        choice = response.choices[0]
        if getattr(choice, "finish_reason", "stop") != "stop":
            tracing.warning("模型输出未完成", task=task)
            return None
        result = json.loads(choice.message.content, object_pairs_hook=_unique_fields, parse_constant=_invalid_number)
        return result if isinstance(result, dict) else None
    except (HTTPException, StaleTurn):
        raise
    except Exception as exc:
        # No source text, prompts or model output in the log.
        tracing.warning("模型结果不可用", exc, task=task)
        log.warning("%s response unavailable (%s)", key, type(exc).__name__)
        return None
