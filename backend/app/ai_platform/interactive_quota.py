"""Reserve before sending. Disconnects, crashes and unknown usage cannot free the same budget twice."""
from datetime import datetime, timedelta, timezone
from threading import Lock

from fastapi import HTTPException
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError

from ..config import settings
from ..db import SessionLocal
from ..models.platform import InteractiveUsage as Usage
from . import request_budget


class QuotaExceeded(HTTPException):
    def __init__(self, message):
        super().__init__(429, message)


def estimate(params, *, budget=None):
    output = params.get("max_completion_tokens") or params.get("max_tokens")
    if type(output) is not int or output < 1:
        raise QuotaExceeded("请先为交互模型设置输出上限。")
    if budget is None:
        model = params.get("model", "")
        provider = "openai" if model.startswith("gpt-") else "deepseek" if model.startswith("deepseek") else "cloud"
        budget = request_budget.estimate(provider, model, params)
    return budget.input_tokens + budget.output_reserve


class Ticket:
    def __init__(self, actor, day, reserved):
        self.actor, self.day, self.reserved = actor, day, reserved
        self._lock = Lock()

    def settle(self, incoming, outgoing):
        if any(type(v) is not int or v < 0 for v in (incoming, outgoing)) or not incoming:
            return
        with self._lock:
            if self.reserved is None:
                return
            difference = incoming + outgoing - self.reserved
            self.reserved = None
        if difference:
            try:
                with SessionLocal.begin() as db:
                    db.execute(update(Usage).where(Usage.actor == self.actor, Usage.day == self.day)
                               .values(tokens=Usage.tokens + difference))
            except SQLAlchemyError:
                # Reservation is durable. Never retry a possibly committed refund.
                import logging
                logging.getLogger(__name__).warning("互动额度结算失败，保留预扣")


def reserve(actor, params, *, budget=None):
    cost = estimate(params, budget=budget)
    if not actor or cost > settings.AI_INTERACTIVE_REQUEST_TOKENS:
        raise QuotaExceeded("本次输入及预留输出超过单次云端上限，请缩短问题、减少附件或另起简短对话。")
    day = datetime.now(timezone(timedelta(hours=8))).date()
    limit = settings.AI_INTERACTIVE_DAILY_TOKENS
    exhausted = "本账号今日云端交互额度不足，请精简内容或北京时间次日再试。"
    if cost > limit:
        raise QuotaExceeded(exhausted)
    try:
        with SessionLocal.begin() as db:
            insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
            stmt = insert(Usage).values(actor=actor, day=day, tokens=cost).on_conflict_do_update(
                index_elements=[Usage.actor, Usage.day], set_={"tokens": Usage.tokens + cost},
                where=Usage.tokens <= limit - cost)
            if db.scalar(stmt.returning(Usage.tokens)) is None:
                raise QuotaExceeded(exhausted)
    except SQLAlchemyError:
        raise HTTPException(503, "暂时无法核对云端额度，未发起模型调用。") from None
    return Ticket(actor, day, cost)
