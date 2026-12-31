"""Local, explainable matching for the home composer. A match is never an instruction."""

import json
import re
import unicodedata
from difflib import SequenceMatcher
from hashlib import sha256
from typing import NamedTuple

from . import context_policy, execution_assets

KINDS = {"task": "历史任务", "knowledge": "项目知识", "experience": "已审核经验"}
_VERSION = re.compile(r"(?<![a-z0-9])v\d+(?:\.\d+)*(?![a-z0-9])", re.I)
_GENERIC = re.compile(
    r"帮我|请问|请帮忙|看一下|生成|编写|测试用例|写用例|用例|需求|任务|测试|回归|排查|检查|验证|查询|"
    r"查看|研发进度|开发进度|版本状态|项目|进展|系统|确认|业务|规则|分析|对照|核对|一下|prd|bug"
)


def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold()


def target_version(goal, version):
    versions = set(_VERSION.findall(normalize(goal.split("\n\n【任务参考", 1)[0])))
    return version or (versions.pop() if len(versions) == 1 else "")


def terms(text):
    """Chinese bigrams work across different word boundaries. Ignore generic task verbs and IDs."""
    text = _GENERIC.sub(" ", _VERSION.sub(" ", normalize(text)))
    words = set(re.findall(r"[a-z][a-z0-9_-]+", text))
    for part in re.findall(r"[\u3400-\u9fff]{2,}", text):
        words.update(part[i : i + 2] for i in range(len(part) - 1))
    return words


def reason(goal, item):
    # Match with bigrams but show people the original, contiguous phrase.
    query = _GENERIC.sub(" ", _VERSION.sub(" ", normalize(goal)))
    source = "\n".join((item["title"], item["content"], item["project"]))
    match = SequenceMatcher(None, query[:200], normalize(source), autojunk=False).find_longest_match()
    phrase = query[match.a : match.a + min(24, match.size)].strip()
    return f"匹配「{phrase}」" if len(phrase) >= 2 else "与任务目标相关"


def excerpt(text):
    # Prior links and story numbers must never become the new task's target.
    text = text.split("\n\n【任务参考", 1)[0]
    text = re.sub(r"(?s)\x60{3}.*?(?:\x60{3}|$)", "", text)
    return re.sub(
        r"https?://\S+|#\s*\d+|(?:禅道(?:需求)?号?|需求号)\s*[:：]?\s*\d+", "", text, flags=re.I
    ).strip()


class Source(NamedTuple):
    kind: str
    key: str
    title: str
    text: str
    version: str
    project: str
    updated: str
    identity: tuple | int
    tags: str = ""


def sources(w, folder_id, version, exclude, requested=None, knowledge_only=False):
    """Reapply access & retention checks even when opening a previously confirmed reference."""
    folder = w.folder(folder_id)
    wanted = set(requested or ())
    if not knowledge_only and (
        requested is None or any(k.startswith(("task:", "item:", "job:")) for k in wanted)
    ):
        for info, text in w.reusable_tasks(folder_id, exclude, wanted):
            fid = info["folder_id"]
            if version and info["version"] and normalize(version) != normalize(info["version"]):
                continue
            yield Source(
                "task",
                info["key"],
                info["title"],
                text,
                info["version"],
                w.folders[fid].name if fid else "",
                info["updated"],
                (fid, info["kind"], info["source_key"]),
            )

    for f in [folder] if folder else w.folders.values():
        key = f"knowledge:{f.id}"
        if requested is not None and key not in wanted:
            continue
        if f.knowledge.strip() and context_policy.within_days(f.knowledge_updated, w.policy["knowledge_days"]):
            yield Source(
                "knowledge",
                key,
                f.name,
                f.knowledge,
                "",
                f.name,
                f.knowledge_updated.isoformat(),
                f.revision,
            )

    if knowledge_only or "test" not in w.allowed:
        return
    ids = [int(k[11:]) for k in wanted if k.startswith("experience:")]
    if requested is not None and not ids:
        return
    query = w.approved_assets(folder, version)
    asset = execution_assets.ExecutionAsset
    if ids:
        query = query.filter(asset.id.in_(ids))
    # Rank by reviewed text first. Large runs, evidence and scripts are not search fields.
    run, batch = execution_assets.ec.ExecutionRun, execution_assets.ec.ExecutionBatch
    fields = query.with_entities(
        asset.id,
        asset.content,
        asset.revision,
        asset.reviewed_at,
        asset.run_id,
        run.case_revision,
        run.case_title,
        run.version,
        run.product,
        run.module_name,
        batch.project,
    )
    for x in fields.yield_per(100):
        data = x.content
        assertions = data.get("assertions", "").split("已核验结果", 1)[0].strip()
        content = "\n".join(
            f"{label} · {value}"
            for label, value in [
                ("适用条件", data.get("condition")),
                ("适用边界", data.get("boundary")),
                ("核对项", assertions[:1200]),
            ]
            if value
        )
        yield Source(
            "experience",
            f"experience:{x.id}",
            x.case_title,
            content,
            x.version,
            x.project or x.product,
            x.reviewed_at.isoformat(),
            (x.revision, x.run_id, x.case_revision),
            f"{x.product} {x.module_name}",
        )


def verified(w, ranked, folder_id, version):
    # Validate the best matches against current cases and verified runs in small batches.
    # An unrelated newer approval must not hide an older, relevant experience.
    query = w.approved_assets(w.folder(folder_id), version)
    asset = execution_assets.ExecutionAsset
    for start in range(0, len(ranked), 12):
        group = ranked[start : start + 12]
        ids = [int(source.key.split(":")[1]) for source in group]
        rows = query.filter(asset.id.in_(ids)).all()
        valid = {
            (f"experience:{x['id']}", x["revision"])
            for x in execution_assets._list(w.db, rows)
            if not x["stale"]
        }
        for source in group:
            if (source.key, source.identity[0]) in valid:
                yield source


def candidates(w, goal, folder_id, version, exclude, requested=None):
    """Rank new matches. Existing links are checked by identity, independent of their current rank."""
    if requested is None and len("".join(goal.split())) < 2 and (goal or not folder_id):
        return []
    goal = w.clean(goal.split("\n\n【任务参考", 1)[0])
    words = terms(goal)
    if requested is None and not words and not folder_id:
        return []
    results = {kind: [] for kind in KINDS}
    for source in sources(
        w, folder_id, version, exclude, requested, knowledge_only=requested is None and not words
    ):
        text = excerpt(source.text)
        title = excerpt(source.title) or KINDS[source.kind]
        if not text:
            continue
        title_hits = words & terms(title)
        hits = title_hits | (words & terms(text))
        if source.kind == "experience":
            hits |= words & terms(source.project + " " + source.tags)
        if not hits and requested is None and not (folder_id and source.kind == "knowledge"):
            continue
        score = 2 * len(hits) + len(title_hits) + bool(version and source.version)
        results[source.kind].append((score, source._replace(text=text, title=title)))

    matches = []
    for kind, group in results.items():
        group.sort(key=lambda pair: (pair[0], pair[1].updated, pair[1].key), reverse=True)
        ranked = [source for _, source in group]
        if kind == "experience" and ranked:
            ranked = verified(w, ranked, folder_id, version)
        for index, source in enumerate(ranked):
            if requested is None and index == 3:
                break
            item = dict(
                id=source.key,
                kind=kind,
                title=w.clean(source.title),
                version=w.clean(source.version),
                project=w.clean(source.project),
                content=w.clean(source.text)[:2000],
            )
            # A changed source must be previewed and selected again. Never accept text from the client.
            item["stamp"] = sha256(json.dumps([item, source.identity], sort_keys=True).encode()).hexdigest()
            if requested is not None:
                item["reason"] = KINDS[kind]
            elif kind == "knowledge" and folder_id:
                item["reason"] = "当前项目的知识"
            else:
                item["reason"] = reason(goal, item)
            matches.append(item)
    return matches


def resolve(w, row):
    links = row.reference_links or []
    if not links:
        return dict(references=[], unavailable=0)
    items = candidates(w, "", row.folder_id or 0, row.version, set(), requested=[link["id"] for link in links])
    valid = {(item["id"], item["stamp"]): item for item in items}
    refs = [valid[(ref["id"], ref["stamp"])] for ref in links if (ref["id"], ref["stamp"]) in valid]
    return dict(references=refs, unavailable=len(links) - len(refs))
