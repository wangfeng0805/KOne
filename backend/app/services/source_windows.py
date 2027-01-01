"""Disjoint character ownership for source evidence, with separate reading aids."""

from bisect import bisect_right
from itertools import groupby, islice
import re

from ..domain.text_rules import ADDRESS_RE, image_addresses

CHARS = 12_000
SENTENCES = 24
CONTEXT = 192
_PAGE = re.compile(r"^--- 第 (\d+) 页 ---$")
_BREAK = re.compile(r"[\n。；;！]+")
_CONDITION = re.compile(r"仅|只允许|不得|不能|禁止|不允许|除非|必须|如果|若|当|无权|例外|但是")
_DEPENDENT = re.compile(r"^\s*(?:但|且|否则|除非|例外|其中|如未|不过)|^[^。；;\n]{1,96}除外")
_HEADING = re.compile(r"^\s*(?:#{1,6}\s|--- 第 \d+ 页 ---|验收(?:标准|条件|要求)[：:]?)")
_RULE = re.compile(r"\|(?:\s*:?-+:?\s*\|)+$")


def _end(text: str, start: int) -> int:
    limit = min(start + CHARS, len(text))
    boundaries = [m.end() for m in islice(_BREAK.finditer(text, start, limit), SENTENCES + 1)]
    if len(boundaries) <= SENTENCES and limit == len(text):
        return limit
    if not boundaries:
        # In prose without punctuation, move a nearby condition to the next
        # segment as a whole. If even that is impossible, context is separate.
        # A multi-character prohibition can start at the last owned character.
        match = _CONDITION.search(text, max(start, limit - CONTEXT), limit + 4)
        return min(match.start(), limit) if match else limit
    index = min(SENTENCES, len(boundaries)) - 1
    while index:
        stop = boundaries[index]
        last = text[boundaries[index - 1] : stop]
        if not (_HEADING.match(last) or _DEPENDENT.match(text[stop : stop + CONTEXT])):
            break
        index -= 1
    return boundaries[index]


def split(sid: int, name: str, body: str) -> list[tuple]:
    """The five-tuple, including offsets, is part of the persisted source version."""
    windows = []
    start = 0
    while True:
        stop = _end(body, start)
        windows.append((sid, name, start, stop, body[start:stop]))
        if stop == len(body):
            return windows
        start = stop


class Positions:
    """Index once per document. Page labels and headers remain part of the raw text."""

    def __init__(self, body: str):
        self.body = body
        self.starts = [0]
        self.pages = []
        self.headers = {}
        header = None
        previous = ""
        for number, raw in enumerate(body.split("\n")):
            line = raw.strip()
            if page := _PAGE.fullmatch(line):
                self.pages.append((number, int(page[1])))
            elif not line:
                pass
            elif (line.startswith("|") and line.endswith("|")) or "\t" in line:
                if _RULE.fullmatch(line) and previous.startswith("|"):
                    header = (number - 1, previous)
                if header is None:
                    header = (number, line)
                self.headers[number] = header
            else:
                header = None
            previous = line
            self.starts.append(self.starts[-1] + len(raw) + 1)

    def describe(self, start: int, stop: int) -> dict:
        if start == stop:
            return dict(location="无正文", context={})
        first = bisect_right(self.starts, start) - 1
        last = bisect_right(self.starts, stop - 1) - 1
        lines = str(first + 1) if first == last else f"{first + 1}–{last + 1}"
        location = f"第 {lines} 行 · 字符 {start + 1}–{stop}"
        if self.pages:
            active = [page for i, page in self.pages if i <= first]
            covered = active[-1:] + [page for i, page in self.pages if first < i <= last]
            if covered:
                pages = f"第 {covered[0]} 页"
                if len(covered) > 1:
                    pages += f"至第 {covered[-1]} 页"
                location = pages + " · " + location
        hints = {}
        for i in range(first, last + 1):
            if entry := self.headers.get(i):
                if entry[0] < first:
                    hints["header"] = entry[1][:512]
                break
        if start and not _BREAK.fullmatch(self.body[start - 1]):
            hints["before"] = self.body[max(0, start - CONTEXT) : start]
        if stop < len(self.body) and not _BREAK.fullmatch(self.body[stop - 1]):
            hints["after"] = self.body[stop : stop + CONTEXT]
        return dict(location=location, context=hints)


def context(body: str, start: int, stop: int) -> dict:
    return Positions(body).describe(start, stop)["context"]


def location(body: str, start: int, stop: int) -> str:
    return Positions(body).describe(start, stop)["location"]


def details(windows: list[tuple]) -> list[dict]:
    result = []
    for _, group in groupby(windows, key=lambda w: w[0]):
        parts = list(group)
        index = Positions("".join(w[-1] for w in parts))
        result.extend(index.describe(a, b) for _, _, a, b, _ in parts)
    return result


def mask_ocr(body: str, title="", *, addresses=None) -> str:
    """Mask the whole OCR region before slicing, preserving character coordinates."""
    if addresses is None:
        addresses = image_addresses({0: (title, body)})
    if not addresses:
        return body

    def replace(match):
        if match[0].lower() not in addresses:
            return match[0]
        width = len(match[0])
        return "〔图片地址待核原图〕".ljust(width, "＊")[:width]

    return ADDRESS_RE.sub(replace, body)


def documents(windows):
    """Reassemble the disjoint windows into sid -> (title, body)."""
    originals = {}
    for sid, group in groupby(windows, key=lambda w: w[0]):
        parts = list(group)
        originals[sid] = (parts[0][1], "".join(w[-1] for w in parts))
    return originals


def masked(windows: list[tuple]) -> list[tuple]:
    """Raw segment boundaries apply unchanged to previews and reading hints."""
    docs = documents(windows)
    addresses = image_addresses(docs)
    visible = {sid: mask_ocr(body, addresses=addresses) for sid, (_, body) in docs.items()}
    return [(sid, name, a, b, visible[sid][a:b]) for sid, name, a, b, _ in windows]


class Batch(dict):
    """Keep (title, body) compatible with existing coverage builders."""

    def __init__(self):
        super().__init__()
        self.documents = {}
        self.addresses = set()

    def bind(self, windows, first, stop):
        """Bind authorized source ranges for masking. Never send full bodies as hints."""
        docs = documents(windows)
        # An address from an earlier batch can be copied to a later answer or scope.
        self.addresses = image_addresses(docs)
        self.documents = {sid: (docs[sid][1], a, b) for sid, _, a, b, _ in windows[first:stop]}
