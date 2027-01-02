"""Storage boundary for diagnostic snapshots. Never stringify arbitrary SDK objects."""
import json
import math
import re

from .credentials import Credentials, _distinct, _DuplicateField


_MASK = "[已脱敏]"
_CUT = "[已截断]"
_INTERNAL = re.compile(r"(?:reasoning|thinking|chain[_ -]?of[_ -]?thought)(?:[_ -]?(?:content|details|text))?", re.I)
_FIELD = (
    r"(?:[a-z0-9]+[_-]){0,4}(?:api[ _-]?key|app[ _-]?key|access[ _-]?key(?:[ _-]?id)?|"
    r"(?:client|app|access|api|jwt|signing|webhook|secret|tenant)[ _-]?(?:secret|key|id)|"
    r"(?:application[ \t]*\(client\)|directory[ \t]*\(tenant\))[ \t]*id|"
    r"access[ _-]?key[ _-]?secret|(?:access|auth|refresh|id|session|bearer|api)[ _-]?token|token|secret|password|passwd|pwd|"
    r"private[ _-]?key|session[ _-]?id|signature|sig|auth|authorization|cookie|headers?|"
    r"b64_json|base64|image(?:[ _-]?(?:url|data))?|file[ _-]?data|"
    r"手机号?|电话(?:号码)?|身份证号?|授权码|密码|口令|密钥|秘钥|凭据|凭证|令牌|验证码|"
    r"phone|mobile|passport|id[ _-]?card|bank[ _-]?card|银行卡号?|信用卡号?|"
    r"database[ _-]?url|connection[ _-]?string|数据库连接(?:串|地址)?)"
)
_SENSITIVE = re.compile(_FIELD, re.I)
# Unstructured messages include URL parameters, HTTP headers and embedded JSON snippets.
_HEADER = re.compile(r"(?i)(?:authorization|(?:set-)?cookie|x-api-key)\s*[:=]([^\r\n]+)")
_PAIR = re.compile(
    r"(?i)(?<![a-z0-9])((?:" + _FIELD + "|" + _INTERNAL.pattern + r"""|key)[\\'"]*"""
    r"(?:\s*(?:[:：=＝|｜]|是(?!否)|为|\bis\b)\s*|[ \t]+(?=[a-z0-9_-]{6})))"
    r"""("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\r\n,，;；&|]+)"""
)
_PRIVATE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|\Z)", re.S)
_THOUGHT = re.compile(r"(?is)<(?:think|thinking|analysis|reasoning)\b[^>]*>.*?(?:</(?:think|thinking|analysis|reasoning)>|\Z)")
_URL_USER = re.compile(r"(?i)([a-z][a-z0-9+.-]{1,24}://)[^\s/?#]+@")
_URL_QUERY = re.compile(r"""(?i)([a-z][a-z0-9+.-]{1,24}://[^\s?#'"<>]*[?#])[^\s'"<>，。]+""")
_BINARY = re.compile(r"(?i)data:[^,\s]{0,128};base64,[a-z0-9_+/=-]+(?:\r?\n[a-z0-9_+/=-]+)*|[a-z0-9_+/-]{100,}={0,2}")
_TOKEN = re.compile(
    r"(?i)(?<![a-z0-9])(?:bearer|basic)\s+[a-z0-9_+./~=-]+|(?<![a-z0-9])(?:sk-|gh[porsu]_|github_pat_|AKIA)[a-z0-9_-]{12,}|"
    r"(?<![a-z0-9])eyJ[a-z0-9_-]+\.[a-z0-9_-]+\.[a-z0-9_-]*"
)
_PERSONAL = re.compile(
    r"(?i)[a-z0-9_.+%-]{1,128}[ \t]*[@＠][ \t]*[a-z0-9.-]+\.[a-z]{2,}|"
    r"(?<!\d)(?:\d{17}[\dx]|(?:(?:\+|00)?86[ -]?)?1[3-9]\d[ -]?\d{4}[ -]?\d{4}|"
    r"(?:\+|00)852[ -]?\d{4}[ -]?\d{4}|(?:\d[ -]?){15,18}\d)(?!\d)|"
    r"(?<![a-z0-9])[a-z]{1,2}\d{6}\([0-9a]\)"
)
# Some credential tables put the value on the line after the expiry date.
_SECRET_ROW = re.compile(
    r"(?im)((?:client[ _-]?secret|客户端密钥)[^\n]{0,200}\n[ \t|]*(?:value|值)[ \t]*[|｜:：=＝][ \t]*)([^\n|｜]+)"
)


class Redactor:
    """Handle JSON-wrapped strings and repeated credentials within one event."""

    def __init__(self):
        self.credentials = Credentials()
        self.secrets = set()
        self.parents = set()

    def mask_echoes(self, value):
        value = self.credentials.echoes(value)
        if not self.secrets:
            return value
        return _echoes(value, sorted(self.secrets, key=len, reverse=True))

    def _mask(self, value):
        # Also suppress a bare copy echoed in an assistant answer or provider error.
        for item in value.values() if isinstance(value, dict) else (value,):
            if isinstance(item, str) and len(self.secrets) < 128:
                token = re.match(r"(?i)(?:(?:bearer|basic)\s+)?([a-z0-9_+./~@$!=-]{8,256})(?!\w)",
                                 item.strip(" \t\r\n\"'"))
                if token:
                    self.secrets.add(token[1])
        return _MASK

    def clean(self, value, depth=0):
        if depth == 0:
            value = self.credentials.clean(value)
        if depth > 14 or id(value) in self.parents:
            return _CUT
        if isinstance(value, (dict, tuple, list)):
            self.parents.add(id(value))
            try:
                if not isinstance(value, dict):
                    return [self.clean(item, depth + 1) for item in value]
                if value.get("type") in ("reasoning", "thinking", "redacted_thinking", "input_image", "image", "base64"):
                    return _MASK
                return {
                    self._text(key, depth): self._mask(item) if _SENSITIVE.fullmatch(key.strip())
                    else self.clean(item, depth + 1)
                    for key, item in value.items() if isinstance(key, str) and not _INTERNAL.fullmatch(key.strip())
                }
            finally:
                self.parents.remove(id(value))
        if isinstance(value, str):
            return self._text(value, depth)
        if value is None or isinstance(value, (int, bool)) or isinstance(value, float) and math.isfinite(value):
            return value
        return _MASK

    def _text(self, text, depth):
        text = text.replace("\x00", "").encode("utf-8", "replace").decode()
        if text.lstrip().startswith(("{", "[")):
            try:
                data = json.loads(text, object_pairs_hook=_distinct)
            except _DuplicateField:
                # Do not silently turn an ambiguous model response into valid tool arguments.
                return _MASK
            except (ValueError, RecursionError):
                pass
            else:
                safe = self.clean(data, depth + 1)
                return text if safe == data else json.dumps(safe, ensure_ascii=False)
        text = _THOUGHT.sub("", text)
        text = _PRIVATE.sub(_MASK, text)
        text = _URL_USER.sub(r"\1" + _MASK + "@", text)
        text = _URL_QUERY.sub(r"\1" + _MASK, text)
        text = _SECRET_ROW.sub(lambda m: m[1] + self._mask(m[2]), text)
        text = _HEADER.sub(lambda m: self._mask(m[1]), text)
        text = _PAIR.sub(lambda m: m[1] + self._mask(m[2]), text)
        text = _TOKEN.sub(_MASK, text)
        return _PERSONAL.sub(_MASK, _BINARY.sub(_MASK, text))


def _echoes(value, secrets):
    if isinstance(value, dict):
        return {k: _echoes(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [_echoes(v, secrets) for v in value]
    if isinstance(value, str):
        # Avoid holding secret values in the process-wide regular expression cache.
        for secret in secrets:
            value = value.replace(secret, _MASK)
    return value


def _size(value):
    return len(json.dumps(value, ensure_ascii=False).encode())


def _clip(value, limit):
    if _size(value) <= limit:
        return value
    if isinstance(value, str):
        # Character boundaries are not byte boundaries. Account for escaped control characters too.
        prefix = value.encode()[:limit - _size(_CUT)].decode(errors="ignore")
        while _size(prefix + _CUT) > limit:
            prefix = prefix[:len(prefix) * 4 // 5]
        return prefix + _CUT
    if not isinstance(value, (list, dict)) or limit < 40:
        return _CUT
    # Leave room for later fields (especially the response to a very large model request).
    mapping = isinstance(value, dict)
    items = value.items() if mapping else enumerate(value)
    result = {}
    remaining = limit - 2
    for i, (key, item) in enumerate(items):
        cost = (2 if i else 0) + (_size(key) + 2 if mapping else 0)
        budget = remaining - cost
        if i + 1 < len(value):
            budget = min(budget - 32, budget // 2)
        if budget < _size(_CUT):
            result["_notice"] = _CUT
            break
        result[key] = _clip(item, budget)
        remaining -= cost + _size(result[key])
    return result if mapping else list(result.values())


def sanitize(value, *, limit=262144):
    """Make a redacted JSON snapshot, applying the byte budget only after masking."""
    if limit < _size(_CUT):
        return None
    snapshot = Redactor()
    return _clip(snapshot.mask_echoes(snapshot.clean(value)), limit)


def _get(obj, key, default=None):
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def completion_data(response):
    """Project visible output only. Caller sanitizes this together with the request."""
    choices = []
    for choice in _get(response, "choices") or []:
        msg = _get(choice, "message")
        content = _get(msg, "content")
        if isinstance(content, list):
            content = [_get(part, "text") for part in content if _get(part, "type") in ("text", "output_text")]
        visible = {"role": _get(msg, "role", "assistant"), "content": content}
        for call in _get(msg, "tool_calls") or []:
            fn = _get(call, "function")
            visible.setdefault("tool_calls", []).append({
                "id": _get(call, "id"), "type": _get(call, "type", "function"),
                "function": {"name": _get(fn, "name"), "arguments": _get(fn, "arguments")},
            })
        if _get(msg, "refusal"):
            visible["refusal"] = _get(msg, "refusal")
        choices.append({"finish_reason": _get(choice, "finish_reason"), "message": visible})
    return {"choices": choices}
