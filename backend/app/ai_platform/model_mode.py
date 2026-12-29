"""Request-scoped model choice. Workers explicitly restore the submitting turn's choice."""
from contextlib import contextmanager
from contextvars import ContextVar

CLOUD_MODES = ("cloud", "chatgpt")
MODES = ("hybrid", "local", *CLOUD_MODES)
_mode = ContextVar("ai_model_mode", default=None)


def current_mode():
    from .model_settings import snapshot
    default = snapshot().mode
    return "local" if default == "local" else (_mode.get() or default)


@contextmanager
def use_mode(mode: str):
    if mode not in MODES:
        raise ValueError("Unsupported model mode")
    token = _mode.set(mode)
    try:
        yield
    finally:
        _mode.reset(token)
