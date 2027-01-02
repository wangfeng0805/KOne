"""Model data boundary. Capabilities can be narrowed for a call, never widened."""
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
import logging
import re

from ..config import settings
from ..db import SessionLocal
from .credentials import has_credentials as has_credentials, redact_credentials as redact_credentials
from .model_mode import current_mode
from .trace_privacy import Redactor

_local = ContextVar('ai_data_local_only', default=False)
_REFERENCE = re.compile(r'(?:ek:\d+:\d+:(?:\d+|summary)|br:\d+:\d+|archive:\d+)')
_IMAGE = re.compile(r'data:image/(?:png|jpe?g|webp|gif);base64,[a-zA-Z0-9+/]+=*')


class DataPolicyError(RuntimeError):
    """A safe, non-retryable refusal before contacting a provider."""


@contextmanager
def local_only():
    token = _local.set(True)
    try:
        yield
    finally:
        _local.reset(token)


def restricted():
    return _local.get()


def cloud_enabled():
    return settings.AI_ALLOW_CLOUD_DATA and not _local.get() and current_mode() != 'local'


def audit(actor, action, reason):
    from ..services.ai_safety import record_event
    record_event(actor, 'gateway', action, reason)


def redact(text: str) -> str:
    return redact_batch([text])[0]


def redact_batch(texts):
    session = Redactor()
    return session.mask_echoes(session.clean(texts))


def permitted(citations, actor, *, scope="qa"):
    if not cloud_enabled():
        return False
    if not citations:
        return True
    if not actor:
        return False
    try:
        from ..services.knowledge_acl import cloud_permitted
        with SessionLocal() as db:
            return cloud_permitted(db, sorted(citations), username=actor, scope=scope) is True
    except Exception:
        logging.getLogger(__name__).warning('Knowledge cloud permissions unavailable')
        return False


def references(texts, citations=()):
    refs = {s for s in citations if isinstance(s, str) and s.startswith(('ek:', 'br:', 'archive:'))}
    for text in texts:
        if isinstance(text, str):
            refs.update(_REFERENCE.findall(text))
    return refs


class Turn:
    """One set of credential echoes per completion, never shared between requests."""
    def __init__(self, actor, citations, *, allow_cloud, allow_image, scope="qa"):
        self.actor = actor
        self.scope = scope
        self.cleaner = Redactor()
        self.allow_cloud = allow_cloud is True
        self.allow_image = allow_image is True
        self.refs = references((), citations)
        self.has_image = False

    def reject(self, code):
        audit(self.actor, 'blocked', code)
        raise DataPolicyError('资料传输策略不允许此次模型调用，请使用本地模式或核对授权')

    def can_send(self):
        return (self.allow_cloud and (not self.has_image or self.allow_image)
                and permitted(self.refs, self.actor, scope=self.scope))

    def trace_content(self):
        return self.allow_cloud and not self.refs and not restricted()

    def _fields(self, msg, *, outgoing):
        def read(obj, key):
            return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)

        content = read(msg, 'content')
        if isinstance(content, list):
            for part in content:
                kind = read(part, 'type')
                if kind in ('text', 'output_text'):
                    yield part, 'text', read(part, 'text')
                elif kind == 'image_url' and not outgoing:
                    url = read(read(part, 'image_url'), 'url')
                    if not isinstance(url, str) or not _IMAGE.fullmatch(url):
                        self.reject('payload_format')
                    self.has_image = True
                else:
                    self.reject('payload_format')
        elif content is not None:
            yield msg, 'content', content
        if read(msg, 'refusal'):
            yield msg, 'refusal', read(msg, 'refusal')
        for call in read(msg, 'tool_calls') or []:
            fn = read(call, 'function')
            yield fn, 'arguments', read(fn, 'arguments')

    def _sanitize(self, messages, *, outgoing):
        # Learn labeled credentials across the whole turn before masking bare echoes,
        # including copies that appear earlier in a different message or tool call.
        pending = []
        for msg in messages:
            for obj, key, text in self._fields(msg, outgoing=outgoing):
                if not isinstance(text, str):
                    self.reject('payload_format')
                if not outgoing:
                    self.refs.update(_REFERENCE.findall(text))
                pending.append((obj, key, text, self.cleaner.clean(text)))
        changed = False
        for obj, key, text, value in pending:
            value = self.cleaner.mask_echoes(value)
            if text != value:
                if isinstance(obj, dict):
                    obj[key] = value
                else:
                    setattr(obj, key, value)
                changed = True
        if changed:
            audit(self.actor, 'redacted', 'output_redacted' if outgoing else 'input_redacted')

    def prepare(self, messages):
        from ..services.ai_safety import screen_context
        safe = deepcopy(messages)
        self._sanitize(safe, outgoing=False)
        return screen_context(self.actor, safe)

    def finish(self, response):
        choices = getattr(response, 'choices', None) or []
        self._sanitize((choice.message for choice in choices), outgoing=True)
        return response
