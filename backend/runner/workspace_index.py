"""Private, read-only document search for the KASI ONE desktop helper.

The caller supplies the authenticated scope, serializes calls and obtains paths
from a native picker. No file path from a search/read request is ever opened.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
from datetime import datetime, timezone
from zipfile import ZipFile

MAX_BYTES = 8 * 1024 * 1024
MAX_CHARS = 120_000
MAX_FILES = 2_000
MAX_ROOT_CHARS = 12_000_000
MAX_ROOTS = 8
MAX_FILE_ROOTS = 32
MAX_ENTRIES = 20_000
MAX_PINS = 5
TYPES = set("""
md markdown txt rst csv tsv docx xlsx pdf json xml sql html css scss less vue
js jsx ts tsx mjs cjs py java kt scala go php rb swift cs c cpp h hpp rs
""".split())
SKIP_DIRS = {"node_modules", "target", "dist", "build", "vendor", "__pycache__", "venv",
             "secrets", "credentials", "private_keys", "keychains"}
SECRETS = re.compile(r"(?:^|[._-])(?:credentials?|passwords?|passwd|secrets?|tokens?|private[_-]?key|"
                     r"api[_-]?key|id_rsa|id_ed25519|kubeconfig)(?:$|[._-])", re.I)
SENSITIVE_CONTENT = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"(?i:(?:password|passwd|api[_-]?key|access[_-]?token|client[_-]?secret)\s*[\"']?\s*[:=]\s*[\"']?[^\s\"'{}$]{6,})"
)
WORD = re.compile(r"[\u3400-\u9fff]+|[a-z0-9_]+", re.I)
STOP = set("帮我 查找 查询 一下 哪些 能否 这个 这次 如何 需要 相关 分析 根据 文件 文档 什么 关于 查看 请问 是否 知道 现在".split())
GENERIC = TYPES | set("管理 产品 业务 需求 资料 说明 功能 设计 系统 版本 测试 用例 技术 开发 变更 更新 prd test".split())
# In automatic lookup a generic word alone must not surface arbitrary documents.
RECALL_STOP = STOP | GENERIC | set("""
规则 方案 具体 这份 这条 里面 看看 可以 怎么 本地 本机 项目 内容 对话 根据 告诉 我们 进行
还有 还能 介绍 解释 总结 继续 刚才 上次 上面 上述 上一 上文 回答 问题 生成 编写 能够 能不能
这些 那些 一份 给我 列出 所有 我的 结合 基于 之前 之后 多少 提供 进一步 我想 的 吗 呢 请
the and for how what this that are does can you tell me please about
""".split())
RECALL_FILLER = re.compile("|".join(sorted((w for w in RECALL_STOP if not w.isascii()), key=len, reverse=True)))
WINDOWS = os.name == "nt"
POSIX_FD = os.scandir in os.supports_fd and os.open in os.supports_dir_fd


def _terms(value):
    tokens = {}
    for word in WORD.findall(value.casefold()):
        if ord(word[0]) > 127:
            if 2 <= len(word) <= 8:
                tokens[word] = None
            for i in range(len(word) - 1):
                tokens[word[i:i+2]] = None
        elif len(word) > 1:
            tokens[word] = None
    return [word for word in tokens if word not in STOP][:32]


def _keywords(path, text):
    terms = _terms(Path(path).stem) + _terms(text[:4096])
    return list(dict.fromkeys(t for t in terms if t not in GENERIC and not t.isdigit() and len(t) <= 40))


def _parse(data, ext):
    """Extract a bounded prefix. Location labels belong to the text they cite."""
    if ext in ("docx", "xlsx"):
        with ZipFile(io.BytesIO(data)) as archive:
            if len(archive.filelist) > 2500 or sum(it.file_size for it in archive.filelist) > 32 * 1024**2:
                raise ValueError("压缩文档过大")
    if ext == "docx":
        from docx import Document
        doc = Document(io.BytesIO(data))
        for i, p in enumerate(doc.paragraphs, 1):
            yield f"〔第{i}段〕{p.text}"
        for t, table in enumerate(doc.tables, 1):
            for i, row in enumerate(table.rows, 1):
                yield f"〔表{t} 第{i}行〕" + " | ".join(cell.text for cell in row.cells)
    elif ext == "xlsx":
        from openpyxl import load_workbook
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
        try:
            for sheet in book.worksheets:
                if sheet.sheet_state != "visible":
                    continue
                for i, row in enumerate(sheet.iter_rows(values_only=True), 1):
                    yield f"〔{sheet.title} 第{i}行〕" + " | ".join(str(cell) for cell in row if cell is not None)
        finally:
            book.close()
    elif ext == "pdf":
        if not data.startswith(b"%PDF-"):
            raise ValueError("无法读取 PDF")
        from pypdf import PdfReader
        doc = PdfReader(io.BytesIO(data))
        for i, page in enumerate(doc.pages, 1):
            for line in (page.extract_text() or "").splitlines():
                if line.strip():
                    yield f"〔第{i}页〕{line}"
    else:
        if b"\x00" in data:
            raise ValueError("二进制内容")
        try:
            yield data.decode("utf-8-sig")
        except UnicodeDecodeError:
            yield data.decode("gb18030")


def _extract(data, ext):
    lines, size = [], 0
    with contextlib.closing(_parse(data, ext)) as parts:
        for line in parts:
            lines.append(line)
            size += len(line) + 1
            if size > MAX_CHARS:
                break
    text = "\n".join(lines)
    if not text.strip() or SENSITIVE_CONTENT.search(text):
        raise ValueError("空文档或包含敏感字段")
    return text[:MAX_CHARS], int(len(text) > MAX_CHARS)


def _linked(info):
    # Windows junctions are reparse points, not necessarily symlinks.
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _identity(info):
    return f"{info.st_dev}:{info.st_ino}"


def _stamp(info):
    return f"{_identity(info)}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}"


@contextlib.contextmanager
def _directory(path, parent_fd, expected):
    """Pin each directory opened on POSIX. Check for substitutions elsewhere."""
    if not stat.S_ISDIR(expected.st_mode) or _linked(expected):
        raise PermissionError("跳过链接")
    if POSIX_FD:
        fd = os.open(path if parent_fd is None else path.name,
                     os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
        try:
            if not os.path.samestat(expected, os.fstat(fd)):
                raise PermissionError("目录已被替换")
            yield fd
        finally:
            os.close(fd)
    else:
        if path.resolve(strict=True) != path or not os.path.samestat(expected, path.lstat()):
            raise PermissionError("目录已被替换")
        yield None


@contextlib.contextmanager
def _entries(source, parent_fd, expected, single_file):
    if single_file:
        # Never list a selected file's parent. Path and DirEntry both expose
        # .name and .stat(follow_symlinks=False) in the shared scanner below.
        yield None, (source,)
        return
    with _directory(source, parent_fd, expected) as fd, os.scandir(source if fd is None else fd) as entries:
        yield fd, entries


def _same_file(path, raw, stamp):
    opened = _stamp(os.fstat(raw))
    if not WINDOWS:
        return opened == stamp
    # On Windows Python 3.12, stat and fstat can disagree on ctime for the
    # same object. Keep the full path check and compare the handle on volume,
    # file ID, size and mtime, both before and after reading.
    return (opened.rsplit(":", 1)[0] == stamp.rsplit(":", 1)[0]
            and _stamp(path.lstat()) == stamp)


def _load(path, fd, stamp):
    if fd is None and path.resolve(strict=True) != path:
        raise PermissionError("跳过链接")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    raw = os.open(path if fd is None else path.name, flags, dir_fd=fd)
    with os.fdopen(raw, "rb") as stream:
        if not _same_file(path, raw, stamp):
            raise PermissionError("文件已被替换")
        data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES or not _same_file(path, raw, stamp):
            raise PermissionError("文件正在更新")
    return data


def _diff(old, new):
    """Show the first changed passage without retaining an old file snapshot."""
    lines, fresh = old.splitlines(), new.splitlines()
    start = 0
    while start < min(len(lines), len(fresh)) and lines[start] == fresh[start]:
        start += 1
    before, after = "\n".join(lines[start:start+2]), "\n".join(fresh[start:start+2])
    pos = 0
    while pos < min(len(before), len(after)) and before[pos] == after[pos]:
        pos += 1
    offset = max(0, pos - 40)
    return before[offset:offset+200], after[offset:offset+200]


def _hit(row, question, terms, *, recall=False):
    title, text = row["path"].casefold(), row["text"].casefold()
    exact = question in title or question in text
    matched = [term for term in terms if term in title or term in text]
    if not exact and not matched:
        return None
    score = 20 * int(exact) + sum(3 if term in title else 1 for term in matched)
    at = text.find(question)
    if at < 0:
        positions = [text.find(word) for word in sorted(matched, key=len, reverse=True) if word in text]
        at = positions[0] if positions else 0
        if recall and positions:
            # Prefer a passage with several distinct question terms over an
            # isolated mention in the preface or table of contents.
            at = max(positions, key=lambda p: sum(p - 80 <= other < p + 300 for other in positions))
    line = text.count("\n", 0, at) + 1
    start = text.rfind("\n", 0, at) + 1
    label = re.match("〔([^〕]+)〕", row["text"][start:start+100])
    snippet = max(start, at - 100)
    return {"root_id": row["root_id"], "root": row["name"], "path": row["path"],
            "version": row["version"], "score": score, "text": row["text"][snippet:snippet+500],
            "locator": label.group(1) if label else f"第{line}行"}


class Index:
    def __init__(self, storage_directory, scope):
        if not isinstance(scope, str) or not scope.strip():
            raise ValueError("缺少工作空间")
        self.storage = Path(storage_directory).expanduser().resolve()
        self.storage.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db_path = self.storage / (hashlib.sha256(scope.encode()).hexdigest() + ".sqlite3")
        self.db_path.touch(mode=0o600, exist_ok=True)
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS roots (
                  id TEXT PRIMARY KEY, directory TEXT UNIQUE, name TEXT, identity TEXT,
                  offline INTEGER DEFAULT 0, skipped INTEGER DEFAULT 0);
                CREATE TABLE IF NOT EXISTS files (
                  root_id TEXT REFERENCES roots(id) ON DELETE CASCADE, path TEXT,
                  stamp TEXT, version TEXT, text TEXT, truncated INTEGER, PRIMARY KEY(root_id,path));
                CREATE TABLE IF NOT EXISTS summaries (
                  root_id TEXT, path TEXT, size INTEGER, terms TEXT, PRIMARY KEY(root_id,path),
                  FOREIGN KEY(root_id,path) REFERENCES files(root_id,path) ON DELETE CASCADE);
                CREATE TABLE IF NOT EXISTS pins (
                  root_id TEXT, path TEXT, PRIMARY KEY(root_id,path),
                  FOREIGN KEY(root_id,path) REFERENCES files(root_id,path) ON DELETE CASCADE);
                CREATE TABLE IF NOT EXISTS rejected (
                  root_id TEXT REFERENCES roots(id) ON DELETE CASCADE, path TEXT,
                  stamp TEXT, PRIMARY KEY(root_id,path));
                CREATE TABLE IF NOT EXISTS changes (
                  root_id TEXT REFERENCES roots(id) ON DELETE CASCADE, path TEXT,
                  kind TEXT, version TEXT, previous_version TEXT, before TEXT, after TEXT, terms TEXT,
                  PRIMARY KEY(root_id,path));
                CREATE TABLE IF NOT EXISTS prefs (
                  id INTEGER PRIMARY KEY, updated_at TEXT DEFAULT '', parsed INTEGER DEFAULT 0);
                CREATE TABLE IF NOT EXISTS history (query TEXT PRIMARY KEY);
                INSERT OR IGNORE INTO prefs(id) VALUES (1);
            """)
            if db.execute("PRAGMA user_version").fetchone()[0] == 0:
                for row in db.execute("SELECT root_id,path,length(text),substr(text,1,4096) FROM files"):
                    db.execute("INSERT OR REPLACE INTO summaries VALUES(?,?,?,?)",
                               (*row[:3], " ".join(_keywords(row[1], row[3]))))
                db.execute("PRAGMA user_version = 1")

            if db.execute("PRAGMA user_version").fetchone()[0] == 1:
                if not any(row[1] == "kind" for row in db.execute("PRAGMA table_info(roots)")):
                    db.execute("ALTER TABLE roots ADD COLUMN kind TEXT NOT NULL DEFAULT 'folder'")
                db.execute("PRAGMA user_version = 2")

    @contextlib.contextmanager
    def _db(self):
        with contextlib.closing(sqlite3.connect(self.db_path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA secure_delete = ON")
            yield db

    def add(self, absolute_path, expected_identity=None):
        return self._add("folder", [absolute_path], [expected_identity])

    def add_files(self, paths, expected_identities=None):
        if expected_identities is None:
            expected_identities = [None] * len(paths)
        return self._add("file", paths, expected_identities)

    def _add(self, kind, paths, identities):
        if not paths or len(paths) != len(identities):
            raise ValueError("请重新选择资料")
        # Register all or none of a native selection and rescan just once.
        with self._db() as db:
            new = set()
            for chosen, expected in zip(paths, identities):
                try:
                    rid = self._grant(db, kind, Path(chosen), expected)
                except OSError:
                    raise ValueError("选择的资料已变化，请重新选择") from None
                if rid:
                    new.add(rid)
            self._refresh(db, initial=new)
        return self.status()

    def _grant(self, db, kind, chosen, expected):
        if not chosen.is_absolute() or _linked(chosen.lstat()):
            raise ValueError("请选择本机可读的原始文件或文件夹")
        source = chosen.resolve(strict=True)
        info = source.lstat()
        if _linked(info) or (expected is not None and (info.st_dev, info.st_ino) != expected):
            raise ValueError("选择的资料已变化，请重新选择")
        if (source == Path.home() or source.parent == source or source.is_relative_to(self.storage)
                or SECRETS.search(source.name)
                or any(part.startswith((".", "~$")) or part.casefold() in SKIP_DIRS
                       or SECRETS.fullmatch(part) for part in source.parts)):
            raise ValueError("请选择具体的非敏感资料")
        if kind == "file":
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or source.suffix.lower()[1:] not in TYPES or info.st_size > MAX_BYTES):
                raise ValueError("请仅选择受支持且不超过 8 MB 的普通文件")
        elif not stat.S_ISDIR(info.st_mode):
            raise ValueError("请选择本机可读文件夹")
        roots = db.execute("SELECT * FROM roots").fetchall()
        for root in roots:
            previous = Path(root["directory"])
            if previous == source and root["identity"] == _identity(info) and root["kind"] == kind:
                return None
            if source.is_relative_to(previous) or previous.is_relative_to(source):
                raise ValueError("所选资料与现有授权相互包含或已被替换，请先移除原授权")
        limit = MAX_FILE_ROOTS if kind == "file" else MAX_ROOTS
        if sum(root["kind"] == kind for root in roots) >= limit:
            raise ValueError(f"最多关联 {MAX_ROOTS} 个文件夹和 {MAX_FILE_ROOTS} 个单独文件")
        rid = secrets.token_hex(16)
        names = {root["name"].casefold() for root in roots}
        name, suffix = source.name, 2
        while name.casefold() in names:
            name = f"{source.name} ({suffix})"
            suffix += 1
        db.execute("INSERT INTO roots(id,directory,name,identity,kind) VALUES(?,?,?,?,?)",
                   (rid, str(source), name, _identity(info), kind))
        return rid

    def clear(self):
        # Each scope owns its own database. Foreign keys cascade to the local
        # index, highlights, changes and pins without ever opening source files.
        with self._db() as db:
            db.execute("DELETE FROM roots")
            db.execute("DELETE FROM history")
            db.execute("UPDATE prefs SET updated_at='', parsed=0")
        return self.status()

    def remove(self, root_id):
        with self._db() as db:
            if not db.execute("DELETE FROM roots WHERE id=?", (root_id,)).rowcount:
                raise ValueError("未授权的资料")
            db.execute("DELETE FROM history")
        return self.status()

    @staticmethod
    def _pending(db):
        changes = [dict(row) for row in db.execute("""
            SELECT name AS root, changes.* FROM changes JOIN roots ON root_id=id
            ORDER BY changes.rowid DESC LIMIT 100""")]
        for change in changes:
            change["terms"] = json.loads(change["terms"])
        key = hashlib.sha256(json.dumps(changes, sort_keys=True).encode()).hexdigest()
        return changes, key

    @staticmethod
    def _related(db, changes):
        # Intersect only compact keyword lists, never rescan document bodies.
        terms = list(dict.fromkeys(t for item in changes for t in item["terms"]))
        if not terms:
            return []
        changed = {(item["root_id"], item["path"]) for item in changes}
        order = {word: i for i, word in enumerate(terms)}
        matches = []
        for rid, path, tags in db.execute("SELECT root_id,path,terms FROM summaries"):
            if (rid, path) in changed:
                continue
            common = [t for t in tags.split() if t in order]
            if common:
                common.sort(key=order.get)
                matches.append((-len(common), path, rid, "、".join(common[:4])))
        result = []
        for _, path, rid, reason in sorted(matches)[:6]:
            row = db.execute("""SELECT name AS root, root_id, path, version FROM files
                                JOIN roots ON root_id=id WHERE root_id=? AND path=?""", (rid, path)).fetchone()
            result.append(dict(row, reason=reason))
        return result

    def status(self, *, brief=False):
        with self._db() as db:
            roots = [dict(row) for row in db.execute("""
                SELECT id, name, kind, offline, skipped, count(path) AS count FROM roots
                LEFT JOIN files ON id=root_id GROUP BY id ORDER BY roots.rowid""")]
            for root in roots:
                root["offline"] = bool(root["offline"])
            state = {**dict(db.execute("SELECT updated_at,parsed FROM prefs").fetchone()),
                     "roots": roots, "count": sum(root["count"] for root in roots),
                     "skipped": sum(root["skipped"] for root in roots)}
            if brief:
                return state
            changes, key = self._pending(db)
            history = [row[0] for row in db.execute("SELECT query FROM history ORDER BY rowid DESC")]
            pins = [dict(row) for row in db.execute("""
                SELECT name AS root, root_id, path, version FROM pins JOIN files USING(root_id,path)
                JOIN roots ON root_id=id ORDER BY pins.rowid DESC""")]
            return {**state, "history": history, "last_query": history[0] if history else "",
                    "pins": pins, "related": self._related(db, changes),
                    "changes": changes, "changes_key": key,
                    "change_count": db.execute("SELECT count(*) FROM changes").fetchone()[0]}

    def forget(self):
        with self._db() as db:
            db.execute("DELETE FROM history")
        return self.status()

    def ack(self, fingerprint=""):
        with self._db() as db:
            self._refresh(db)
            _, key = self._pending(db)
            if not fingerprint or fingerprint == key:
                db.execute("DELETE FROM changes WHERE rowid IN (SELECT rowid FROM changes ORDER BY rowid DESC LIMIT 100)")
        if fingerprint and fingerprint != key:
            raise ValueError("资料有新变化，请刷新后确认")
        return self.status()

    def scan(self):
        with self._db() as db:
            self._refresh(db)
        return self.status()

    def _refresh(self, db, initial=None):
        parsed = 0
        for root in db.execute("SELECT * FROM roots").fetchall():
            parsed += self._scan_root(db, root, bool(initial and root["id"] in initial))
        db.execute("UPDATE prefs SET updated_at=?, parsed=?",
                   (datetime.now(timezone.utc).isoformat(timespec="seconds"), parsed))

    @staticmethod
    def _change(db, rid, path, kind, version="", old="", before="", after=""):
        terms = _keywords(path, after + " " + before)[:16] if kind != "deleted" else []
        db.execute("INSERT OR REPLACE INTO changes VALUES(?,?,?,?,?,?,?,?)",
                   (rid, path, kind, version, old, before, after, json.dumps(terms)))

    def _scan_root(self, db, root, initial):
        rid, base = root["id"], Path(root["directory"])
        stale = {row["path"]: row for row in db.execute(
            "SELECT path,stamp,version,size FROM files JOIN summaries USING(root_id,path) WHERE root_id=?", (rid,))}
        rejected = dict(db.execute("SELECT path,stamp FROM rejected WHERE root_id=?", (rid,)))
        skipped = parsed = seen = count = size = 0

        single_file = root["kind"] == "file"

        def visit(folder, parent_fd, expected, depth):
            nonlocal skipped, parsed, seen, count, size
            with _entries(folder, parent_fd, expected, single_file) as (fd, entries):
                for entry in entries:
                    seen += 1
                    if seen > MAX_ENTRIES:
                        skipped += 1
                        break
                    name = entry.name
                    if name.startswith((".", "~$")) or name.casefold() in SKIP_DIRS or SECRETS.search(name):
                        continue
                    file = base if single_file else folder / name
                    if file == self.storage or len(str(file)) > 1000:
                        continue
                    try:
                        # Windows DirEntry caches zero file IDs and link counts.
                        info = file.lstat() if WINDOWS else entry.stat(follow_symlinks=False)
                        if _linked(info) or (single_file and not os.path.samestat(expected, info)):
                            continue
                        if stat.S_ISDIR(info.st_mode):
                            if depth < 24:
                                visit(file, fd, info, depth+1)
                            continue
                        ext = file.suffix.lower()[1:]
                        if not stat.S_ISREG(info.st_mode) or ext not in TYPES:
                            continue
                        if (info.st_nlink != 1 or info.st_size > MAX_BYTES or count >= MAX_FILES
                                or size >= MAX_ROOT_CHARS or not info.st_mode & 0o444):
                            skipped += 1
                            continue
                        path = name if single_file else file.relative_to(base).as_posix()
                        previous = stale.get(path)
                        stamp = _stamp(info)
                        if rejected.get(path) == stamp:
                            skipped += 1
                            del rejected[path]
                            continue
                        if previous and previous["stamp"] == stamp:
                            count += 1
                            size += previous["size"]
                            del stale[path]
                            continue
                        data = _load(file, fd, stamp)
                        version = hashlib.sha256(data).hexdigest()[:16]
                        if previous and previous["version"] == version:
                            db.execute("UPDATE files SET stamp=? WHERE root_id=? AND path=?", (stamp, rid, path))
                            size += previous["size"]
                        else:
                            try:
                                text, truncated = _extract(data, ext)
                            except ImportError:
                                # A missing optional parser may become available later.
                                skipped += 1
                                continue
                            except Exception:
                                # A malformed or unsupported document invalidates its old index.
                                db.execute("INSERT OR REPLACE INTO rejected VALUES(?,?,?)", (rid, path, stamp))
                                rejected.pop(path, None)
                                skipped += 1
                                continue
                            parsed += 1
                            size += len(text)
                            if previous:
                                old = db.execute("SELECT text FROM files WHERE root_id=? AND path=?", (rid, path)).fetchone()
                                self._change(db, rid, path, "modified", version, previous["version"], *_diff(old[0], text))
                            elif not initial:
                                self._change(db, rid, path, "added", version, after=text[:200])
                            # Upsert preserves the pin referring to this file as its version changes.
                            db.execute("""INSERT INTO files VALUES(?,?,?,?,?,?) ON CONFLICT(root_id,path)
                                DO UPDATE SET stamp=excluded.stamp, version=excluded.version,
                                text=excluded.text, truncated=excluded.truncated""",
                                       (rid, path, stamp, version, text, truncated))
                            db.execute("INSERT OR REPLACE INTO summaries VALUES(?,?,?,?)",
                                       (rid, path, len(text), " ".join(_keywords(path, text))))
                        stale.pop(path, None)
                        count += 1
                    except (OSError, UnicodeError):
                        skipped += 1

        offline = False
        try:
            info = base.lstat()
            if (_identity(info) != root["identity"] or _linked(info)
                    or (single_file and not stat.S_ISREG(info.st_mode))):
                raise PermissionError("资料身份已变化")
            visit(base, None, info, 0)
        except OSError:
            offline = True
        db.executemany("DELETE FROM rejected WHERE root_id=? AND path=?", ((rid, path) for path in rejected))
        for path, item in stale.items():
            db.execute("DELETE FROM files WHERE root_id=? AND path=?", (rid, path))
            self._change(db, rid, path, "deleted", old=item["version"])
        db.execute("UPDATE roots SET offline=?, skipped=? WHERE id=?", (offline, skipped, rid))
        return parsed

    def recall(self, query):
        """Automatic project lookups don't read or append to personal search history."""
        return {**self.search(query, recall=True), "status": self.status(brief=True)}

    def search(self, query, *, recall=False):
        query = query.strip()[:500]
        question = query.casefold()
        if recall:
            terms = [word for word in _terms(RECALL_FILLER.sub(" ", question))
                     if word not in RECALL_STOP and not word.isdigit()]
        else:
            terms = _terms(question)
        with self._db() as db:
            self._refresh(db)
            if recall and not terms:
                return {"query": query, "results": []}
            hits = []
            pinned = set() if recall else {tuple(row) for row in db.execute("SELECT root_id,path FROM pins")}
            for row in db.execute("SELECT files.*, name FROM files JOIN roots ON root_id=id"):
                result = _hit(row, question, terms, recall=recall)
                if result:
                    if question and (row["root_id"], row["path"]) in pinned:
                        result["score"] += 5
                    hits.append(result)
            if query and not recall:
                db.execute("INSERT OR REPLACE INTO history VALUES(?)", (query,))
                db.execute("DELETE FROM history WHERE rowid NOT IN (SELECT rowid FROM history ORDER BY rowid DESC LIMIT 5)")
        hits.sort(key=lambda it: (-it["score"], it["path"]))
        return {"query": query, "results": hits[:5 if recall else 20]}

    @staticmethod
    def _stale(db, root_id, path, version):
        row = db.execute("SELECT version FROM files WHERE root_id=? AND path=?", (root_id, path)).fetchone()
        if not row:
            return "该文件已移除或不在授权范围内"
        if not version or row["version"] != version:
            return "文件已更新，请重新检索"

    def validate(self, items):
        if (not isinstance(items, list) or not 1 <= len(items) <= 5 or
                any(not isinstance(item, dict) or set(item) != {"root_id", "path", "version"}
                    or not all(isinstance(v, str) and v for v in item.values()) for item in items)):
            raise ValueError("请核对本次选择的资料")
        with self._db() as db:
            self._refresh(db)
            for item in items:
                error = self._stale(db, **item)
                if error:
                    break
        # Commit the refreshed index even when an old reference must be refused.
        if error:
            raise ValueError(error)
        return {"valid": True}

    def pin(self, root_id, path, version):
        with self._db() as db:
            self._refresh(db)
            error = self._stale(db, root_id, path, version)
            if not error:
                existing = {tuple(row) for row in db.execute("SELECT root_id,path FROM pins")}
                if len(existing) >= MAX_PINS and (root_id, path) not in existing:
                    error = "最多固定 5 份资料，请先取消固定"
                else:
                    db.execute("INSERT OR REPLACE INTO pins VALUES(?,?)", (root_id, path))
        if error:
            raise ValueError(error)
        return self.status()

    def unpin(self, root_id, path):
        with self._db() as db:
            self._refresh(db)
            removed = db.execute("DELETE FROM pins WHERE root_id=? AND path=?", (root_id, path)).rowcount
        if not removed:
            raise ValueError("资料未固定或不在授权范围内")
        return self.status()

    def read(self, root_id, path, version=""):
        with self._db() as db:
            self._refresh(db)
            row = db.execute("""SELECT root_id, name AS root, path, version, text, truncated
                FROM files JOIN roots ON root_id=id WHERE root_id=? AND path=?""", (root_id, path)).fetchone()
        if not row:
            raise ValueError("该文件已移除或不在授权范围内")
        if version and row["version"] != version:
            raise ValueError("文件已更新，请重新检索")
        return {**dict(row), "truncated": bool(row["truncated"]), "locator": "正文"}
