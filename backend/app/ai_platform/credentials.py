"""Configuration values in imported text and historical QA artifacts.

One short-lived mask per payload/turn. Learn aliases before removing echoes so
that copies in earlier rows and in nested tool arguments are covered as well.
"""
import json
import re
from urllib.parse import unquote

from ..domain.text_rules import UUID_RE


_ID = (r"application[ \t]*[(（]client[)）][ \t]*id|directory[ \t]*[(（]tenant[)）][ \t]*id|"
       r"(?:client|tenant|secret|app)[ _-]?id|(?:客户端|租户|应用|密钥|秘钥)[ \t]*(?:id|标识)")
_APP_AUTH = r"app[ _-]?key|(?:access|refresh|auth|session|api|id|bearer)[ _-]?token|(?<![_-])token"
_APP_FIELD = re.compile(_APP_AUTH, re.I)
_TOKEN_COUNT = re.compile(r"\d[\d,]*(?:\.\d+)?[kmg]?", re.I)
_SECRET = (r"(?:client[ _-]?secret|app[ _-]?secret|客户端密钥|客户端秘钥|应用密钥)(?:[ \t]*[(（](?:value|值)[)）])?"
           rf"|(?:secret|api)[ _-]?key|password|passwd|{_APP_AUTH}")
_FIELD = re.compile(rf"({_ID})|{_SECRET}", re.I)
_PAIR = re.compile(
    rf"""(?i)(?<![a-z0-9])(?P<label>{_ID}|{_SECRET})['"]?[ \t]*[|｜:：=＝][ \t]*"""
    r"""(?:"(?P<quoted>[^"\r\n]+)"|'(?P<single>[^'\r\n]+)'|“(?P<smart>[^”\r\n]+)”"""
    r"""|(?P<value>(?!\[已脱敏\])(?:(?![|,;&}"'])[\x21-\x7e])+))"""
)
_BEARER = re.compile(r"(?i)(?<![a-z0-9])bearer[ \t]+(?P<value>[a-z0-9_+./~=-]{6,})")
_VALUE_ROW = re.compile(
    r"(?i)(?:client[ _-]?secret|secret[ _-]?id|客户端密钥|客户端秘钥)(?P<details>[^\r\n]{0,180})"
    r"(?:\r?\n[ \t]*){1,3}[|｜]?[ \t]*(?:value|值)[ \t]*[|｜:：=＝][ \t]*(?P<value>[^\r\n|｜]+)"
)
_CONTEXT = re.compile(r"(?i)client|tenant|oauth|smtp|secret|客户端|租户|密钥|秘钥|应用标识|应用[ ]?ID|app[ _-]?(?:id|secret)")
_OTHER = re.compile(r"(?i)(?:api|app)[ _-]?key|password|passwd|bearer|token")
# Matrix citations can contain just the Value cell, with no credential header.
# The characteristic ~ and mixed 40-character token distinguish it from SHA-1.
_FRAGMENT = re.compile(r"(?<![a-zA-Z0-9_.~-])(?=[a-zA-Z0-9_.-]{0,39}~)[a-zA-Z0-9_.~-]{40}(?![a-zA-Z0-9_~-])")
_MASK = re.compile(r"【已脱敏(?:(?:标识|密钥)\d+)?】|\[已脱敏\]|[*＊]+")
_EXPIRY = re.compile(r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}")
_URL_OR_ID = re.compile(rf"(?P<url>https?://[^\s|｜，。]+)|{UUID_RE.pattern}", re.I)
_JSON = re.compile(r'[\[{]\s*["{]')
_SECRET_HEADING = re.compile(r"(?:client[ _-]?secret|客户端密钥)[ \t]*(?:[(（](?:expires?|到期时间)[)）])?", re.I)


class _DuplicateField(ValueError):
    pass


def _distinct(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise _DuplicateField()
    return data


class Credentials:
    def __init__(self):
        self.aliases = {}
        self.parents = set()

    def alias(self, value, identifier=False):
        if not value or _MASK.fullmatch(value):
            return value
        key = value.lower() if UUID_RE.fullmatch(value) else value
        kind = "标识" if identifier else "密钥"
        return self.aliases.setdefault(key, f"【已脱敏{kind}{len(self.aliases) + 1}】")

    def _field_value(self, field, value, *, url_parameter=False):
        # A standalone Token count in model usage is not an access token.
        # Keep schema descriptions usable, but protect explicit numeric keys.
        if not url_parameter and _APP_FIELD.fullmatch(field[0]):
            if field[0].lower() == "token" and _TOKEN_COUNT.fullmatch(str(value)):
                return value
            if str(value).lower() in {"string", "integer", "varchar", "text", "boolean", "bearer"}:
                return value
        return self.alias(str(value), field[1])

    def _text(self, text):
        # Structured tool arguments, including a JSON array prefixed with prose.
        if text and ('{' in text or '["' in text):
            start = _JSON.search(text)
            if start:
                try:
                    original, end = json.JSONDecoder(object_pairs_hook=_distinct).raw_decode(text, start.start())
                except (ValueError, RecursionError):
                    # Do not normalize duplicate fields. The model boundary
                    # rejects ambiguous tool JSON separately.
                    pass
                else:
                    safe = self.clean(original)
                    encoded = text[start.start():end] if original == safe else json.dumps(safe, ensure_ascii=False)
                    if start.start() == 0 and end == len(text):
                        return encoded
                    text = text[:start.start()] + encoded + text[end:]

        def replace(match):
            groups = match.groupdict()
            field = next(key for key in ("value", "quoted", "single", "smart") if groups.get(key))
            value = match[field].strip()
            label = groups.get("label")
            if not value or (label and _SECRET_HEADING.fullmatch(label) and _EXPIRY.fullmatch(value)):
                return match[0]
            if "details" in groups and value.isdigit() and not _EXPIRY.search(match["details"]):
                return match[0]
            if label:
                parameter = match.start() > 0 and match.string[match.start() - 1] in "?&#"
                token = self._field_value(_FIELD.fullmatch(label), value, url_parameter=parameter)
            else:
                token = self.alias(value)
            start = match.start(field) - match.start()
            return match[0][:start] + match[field].replace(value, token) + match[0][start + len(match[field]):]

        def contextual_id(match):
            if match["url"]:
                return match[0]
            left = text[max(0, match.start() - 60):match.start()].split("\n")[-1]
            right = text[match.end():match.end() + 32].split("\n")[0]
            if _CONTEXT.search(left) or _CONTEXT.search(right):
                return self.alias(match[0], True)
            return match[0]

        if _CONTEXT.search(text) or _OTHER.search(text):
            text = _VALUE_ROW.sub(replace, text)
            text = _BEARER.sub(replace, text)
            text = _PAIR.sub(replace, text)
            if "-" in text and len(text) >= 36:
                # Preserve unrelated references in URLs. Known values are still
                # removed from these by the echo pass.
                text = _URL_OR_ID.sub(contextual_id, text)
        if "~" in text:
            text = _FRAGMENT.sub(lambda m: self.alias(m[0]), text)
        return text

    def clean(self, value, *, field=None):
        if isinstance(value, (dict, list, tuple)):
            if id(value) in self.parents:
                return "[已截断]"
            self.parents.add(id(value))
            try:
                if not isinstance(value, dict):
                    return type(value)(self.clean(item, field=field) for item in value)
                result = {}
                # A generic Value field is private only inside a credential
                # object or a row whose label identifies it as such.
                if field is None and any(k in value for k in ("value", "Value", "值")):
                    for label in ("label", "field", "name"):
                        if isinstance(value.get(label), str) and (field := _FIELD.fullmatch(value[label].strip())):
                            break
                    if not field and any(isinstance(k, str) and _SECRET_HEADING.fullmatch(k) for k in value):
                        field = _FIELD.fullmatch("Client Secret")
                for key, item in value.items():
                    tag = key.strip() if isinstance(key, str) else ""
                    context = field if tag.lower() in ("value", "值") else _FIELD.fullmatch(tag)
                    result[key] = self.clean(item, field=context)
                return result
            finally:
                self.parents.remove(id(value))
        if isinstance(value, str):
            return self._field_value(field, value) if field else self._text(value)
        if field and type(value) in (int, float):
            return self._field_value(field, value)
        return value

    def links(self, urls):
        """Return original URLs or empty slots. Never fetch a rewritten address."""
        decoded = [unquote(url) for url in urls]
        filtered = self.echoes(self.clean(decoded))
        return [url if raw == safe else "" for url, raw, safe in zip(urls, decoded, filtered)]

    def echoes(self, value):
        if not self.aliases:
            return value
        keys = sorted((s for s in self.aliases if len(s) >= 6 and not UUID_RE.fullmatch(s)), key=len, reverse=True)
        numeric = {s: self.aliases[s] for s in keys if re.fullmatch(r"-?\d+(?:\.\d+)?(?:e[+-]?\d+)?", s)}
        keys = [s for s in keys if not s.isdigit()]

        def visit(item):
            if isinstance(item, dict):
                return {visit(k): visit(v) for k, v in item.items()}
            if isinstance(item, (list, tuple)):
                return type(item)(visit(x) for x in item)
            if numeric and type(item) in (int, float):
                return numeric.get(str(item), item)
            if isinstance(item, str):
                # Replacing a numeric literal directly would invalidate JSON
                # tool arguments. Only replace complete numeric values.
                if numeric and item.lstrip().startswith(("{", "[")):
                    try:
                        original = json.loads(item, object_pairs_hook=_distinct)
                    except (ValueError, RecursionError):
                        pass
                    else:
                        safe = visit(original)
                        return item if original == safe else json.dumps(safe, ensure_ascii=False)
                if len(item) >= 36 and "-" in item:
                    item = UUID_RE.sub(lambda m: self.aliases.get(m[0].lower(), m[0]), item)
                for key in keys:
                    item = item.replace(key, self.aliases[key])
                if numeric:
                    item = re.sub(r"\d+", lambda m: numeric.get(m[0], m[0]), item)
            return item

        return visit(value)


def redact_credentials(value, *, sources=()):
    """Clean a JSON-like artifact, optionally learning bare echoes from its own authorized sources."""
    mask = Credentials()
    for source in sources:
        mask.clean(source)
    return mask.echoes(mask.clean(value))


def has_credentials(value, *, sources=()):
    return redact_credentials(value, sources=sources) != value
