"""Bounded, local comparison of two immutable Markdown bodies. No AI or remote reads."""
from difflib import SequenceMatcher

from . import feature_prd

_MAX_ROWS = 30  # Per side. A large deletion must not hide the replacement.
_MAX_CHARS = 360


def _excerpt(text, other):
    if len(text) <= _MAX_CHARS:
        return text
    # A one-character edit in a long paragraph may occur far beyond the preview.
    pos = next((i for i, (a, b) in enumerate(zip(text, other)) if a != b), min(len(text), len(other)))
    start = min(max(0, pos - 80), len(text) - _MAX_CHARS)
    end = start + _MAX_CHARS
    return ('…' if start else '') + text[start:end] + ('…' if end < len(text) else '')


def line_changes(before: str, after: str) -> dict:
    a, b = before.splitlines(), after.splitlines()
    first, n, m = 0, len(a), len(b)
    while first < min(n, m) and a[first] == b[first]:
        first += 1
    while min(n, m) > first and a[n-1] == b[m-1]:
        n -= 1
        m -= 1
    # Avoid quadratic matching on long, repetitive tables. Report a changed
    # interval explicitly, without claiming its unchanged rows were removed.
    left, right = a[first:n], b[first:m]
    coarse = (len(left) * len(right) > 250_000 or
              bool(left and right and max(len(left), len(right)) > 5000))
    if coarse:
        changes = [('replace', 0, len(left), 0, len(right))]
    else:
        changes = SequenceMatcher(None, left, right, autojunk=False).get_opcodes()
    lines, counts, clipped = [], [0, 0], False
    for op, i, j, k, l in changes:
        if op == 'equal':
            continue
        for idx, (side, src, lo, hi, other, start, stop) in enumerate((
            ('before', left, i, j, right, k, l), ('after', right, k, l, left, i, j),
        )):
            for offset in range(min(hi - lo, _MAX_ROWS - counts[idx])):
                # Match raw lines first. Redacting whole Markdown documents would collapse
                # multi-line image references and shift every subsequent line number.
                text = feature_prd.for_ai(src[lo + offset])
                peer = feature_prd.for_ai(other[start + offset]) if start + offset < stop else ''
                lines.append(dict(side=side, number=first + lo + offset + 1, text=_excerpt(text, peer)))
                clipped |= len(text) > _MAX_CHARS
            counts[idx] += hi - lo
    return dict(lines=lines, removed=counts[0], added=counts[1], coarse=coarse,
                truncated=clipped or max(counts) > _MAX_ROWS)


def compare(db, library_id, feature_id, baseline, target, bodies):
    before, after = bodies[baseline], bodies[target]
    result = dict(available=True, baseline=baseline, target=target, same=before == after, designs=[])
    if result['same']:
        return result
    result.update(line_changes(before, after))
    # Identify frozen attachments by local reference, even if the caption did not change.
    # Expose only display metadata, never the storage URL or original file key.
    snapshots = [{d['url']: d for d in feature_prd.designs(db, library_id, feature_id, body)}
                 for body in (before, after)]
    for idx, side in enumerate(('before', 'after')):
        for url, design in snapshots[idx].items():
            if url not in snapshots[1-idx]:
                if len(result['designs']) == _MAX_ROWS:
                    result['truncated'] = True
                    break
                result['designs'].append(dict(side=side, title=design['title'],
                                              version=design['version'], node_id=design['node_id']))
    return result
