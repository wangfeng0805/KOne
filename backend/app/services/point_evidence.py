"""Resolve reviewed point locations without copying whole documents into a model turn."""

from collections import defaultdict
import json
import re

from fastapi import HTTPException

from ..ai_platform.data_safety import redact
from ..domain.text_rules import OCR_MARK, extract_anchors, image_addresses
from . import coverage, decision_scope, matrix, source_windows

_LIMIT = re.compile(r"例外|除外|除非|但|禁止|不允许|不得|不可|仅限|仅允许|限制|上限|最多|不超过|须经|必须")
_CLAUSE = re.compile(r"[^。；;！\n]+")
_BOUNDARY = re.compile(r"[。；;！\n]")


def _anchors(text):
    return extract_anchors(_LIMIT.sub(" ", text))


class Sources:
    """A transient index tied to one checked job version. Never serialized or shared."""

    def __init__(self, db, job, card):
        self.version = card.get("_source_version", "")
        all_windows = matrix._windows(job, db) if self.version else []
        matrix.check_source(db, job, card, all_windows)
        # A person may deliberately stop after the analysed prefix. Neither a
        # nearby condition nor an exception may silently bring skipped text back.
        self.windows = all_windows[: card.get("cursor")]
        self.documents = {}
        self.ocr = {}
        self.limits = defaultdict(list)
        self.ignored = decision_scope.terms(job.state.get("confirmed") or {})
        excluded = defaultdict(list)
        for p in card["items"]:
            if (not p.get("selected") or p.get("exclusion")) and (cite := p.get("_citation")):
                excluded[cite[0]].append(cite[1:])
        docs = source_windows.documents(all_windows)
        if not self.version and (job.state.get("attachment_ids") or job.state.get("delivery_review")):
            # Historical manual cards can lack segment pins but still contain an
            # address copied from an image. Read only to redact, never invent a pin.
            docs = coverage.job_sources(db, job, original=True)
        self.addresses = image_addresses(docs)
        stops = {sid: stop for sid, _, _, stop, _ in self.windows}
        for sid, (title, body) in docs.items():
            if sid not in stops:
                continue
            # Mask first so even a host crossing the final cut loses its prefix.
            body = source_windows.mask_ocr(body, title, addresses=self.addresses)[: stops[sid]]
            self.documents[sid] = source_windows.Positions(body)
            marker = OCR_MARK.search(body)
            self.ocr[sid] = marker.start() if marker else len(body)
        for i, (sid, name, offset, _, part) in enumerate(self.windows):
            if name.startswith("Figma《") or sid <= 0:
                continue
            for match in _CLAUSE.finditer(part):
                line = match[0]
                if (
                    offset + match.end() > self.ocr[sid]
                    or not _LIMIT.search(line)
                    or decision_scope.excluded(line, self.ignored)
                    or any(a < match.end() and b > match.start() for a, b in excluded[i])
                ):
                    continue
                ref = (i, match.start(), match.end())
                for term in _anchors(line):
                    self.limits[term].append(ref)

    def _resolve(self, citation, role):
        index, start, end = citation
        if not 0 <= index < len(self.windows):
            raise HTTPException(409, "测试点引文已失效，请重新分析")
        sid, name, offset, _, part = self.windows[index]
        if not 0 <= start < end <= len(part):
            raise HTTPException(409, "测试点引文超出资料段，请核对原文")
        doc = self.documents[sid]
        left, right = offset + start, offset + end
        info = doc.describe(left, right)
        context = info["context"]
        # Retain a condition or negation around a short quote without pulling
        # neighbouring unrelated sentences into this batch.
        prefix = _BOUNDARY.split(context.get("before", ""))[-1]
        suffix = _BOUNDARY.split(context.get("after", ""))[0]
        sentence = prefix + doc.body[left:right] + suffix
        header = context.get("header")
        if header and not decision_scope.excluded(header, self.ignored):
            sentence = header + "\n" + sentence
        meta = dict(
            part_index=index,
            source=redact(name),
            revision=self.version,
            location=info["location"],
            start=start,
            end=end,
            role=role,
        )
        return meta, sentence

    def point(self, point):
        cite = point.get("_citation")
        if not cite or not self.windows:
            return []
        direct = self._resolve(cite, "source")
        links = [direct]
        if decision_scope.excluded(direct[1], self.ignored):
            raise HTTPException(409, f"{point['id']} 的引文包含已排除范围，请核对测试点")
        hits = defaultdict(int)
        for term in _anchors(point["point"] + " " + direct[1]):
            for ref in self.limits.get(term, ()):
                hits[ref] += 1
        seen = {direct[1]}
        for ref, score in sorted(hits.items()):
            if score < 2 or (ref[0] == cite[0] and ref[1] < cite[2] and ref[2] > cite[1]):
                continue
            other = self._resolve(ref, "constraint")
            if other[1] not in seen:
                seen.add(other[1])
                links.append(other)
        return links

    def batch(self, points):
        contexts, pins = {}, {}
        for point in points:
            evidence = self.point(point)
            if not evidence:
                continue
            key = point["id"]
            contexts[key] = [
                dict(role=m["role"], source=m["source"], location=m["location"], text=text)
                for m, text in evidence
            ]
            pins[key] = [dict(m, point_id=key) for m, _ in evidence]
        return (json.dumps(contexts, ensure_ascii=False, separators=(",", ":")) if contexts else ""), pins
