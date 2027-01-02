"""Shared reference rules for Story and task links, including prefetch before a save."""
from concurrent.futures import Future
from threading import Lock
from urllib.parse import urlparse

from ..ai_platform import interrupts
from ..ai_platform.credentials import Credentials
from . import external_docs as ext


def document_key(url):
    parsed = urlparse(url)
    host = parsed.hostname
    return (parsed.scheme, "yuque.com" if host == "www.yuque.com" else host, parsed.path.rstrip("/"))


def shared_key(url, typ):
    if typ == "figma":
        try:
            return ext.canonical_figma_url(url)
        except ext.SourceError:
            return None
    if typ == "yuque":
        return document_key(url)


def _links(links, zentao_host, parent):
    for url in Credentials().links(links[:12]):
        interrupts.checkpoint()
        if not url:
            yield None, [ext.source_brief(None, source_type="other", title="链接已隔离", url="", status="skipped",
                                        message="链接含配置值，未读取。请补充不含凭据的链接。", parent=parent)]
            continue
        host = urlparse(url).netloc
        if host == zentao_host:
            continue
        typ = ext.classify_link(url)
        if typ == "other":
            yield None, [ext.source_brief(None, source_type="other", title=url, url=url, status="skipped",
                                        message="暂不支持自动读取此类链接，如需参考请下载后上传", parent=parent)]
            continue
        yield shared_key(url, typ), url


def _save(planned, parent, shared, save):
    out = []
    for key, value in planned:
        if key is not None and key in shared:
            for row in shared[key]:
                parents = row.setdefault("parents", [row["parent"]])
                if parent not in parents:
                    parents.append(parent)
            continue
        rows = value if isinstance(value, list) and key is None else save(value)
        if key is not None and rows:
            shared[key] = rows
        out.extend(rows)
    return out


def link_sources(db, user, links, zentao_host, kind, parent, shared=None):
    return _save(_links(links, zentao_host, parent), parent, shared if shared is not None else {},
                 lambda url: ext.fetch_link(db, user, url, kind, parent=parent))


def saved_links(rows):
    shared = {}
    for row in rows:
        if row.get("url") and (key := shared_key(row["url"], row["source_type"])) is not None:
            shared.setdefault(key, []).append(row)
    return shared


def save_prepared(db, user, planned, parent, rows):
    return _save(planned, parent, saved_links(rows),
                 lambda result: ext.save_link(db, user, result, "design", parent))


class TaskLinks:
    """Share in-flight document reads within a batch, never between users or jobs."""

    def __init__(self, user, base, rows):
        self.user = user
        self.host = urlparse(base).netloc
        self.saved = set(saved_links(rows))
        self.pending = {}
        self.lock = Lock()

    def prepare(self, links, parent, check):
        for key, url in _links(links, self.host, parent):
            check()
            if isinstance(url, list):
                yield key, url
            elif key is None:
                yield key, ext.prepare_link(self.user, url, parent)
            elif key in self.saved:
                yield key, None  # Add the parent to the stored rows without another read.
            else:
                with self.lock:
                    future = self.pending.get(key)
                    if future is None:
                        self.pending[key] = future = Future()
                        fetch = True
                    else:
                        fetch = False
                if fetch:
                    try:
                        future.set_result(ext.prepare_link(self.user, url, parent))
                    except BaseException as exc:
                        future.set_exception(exc)
                        raise
                yield key, future.result()
