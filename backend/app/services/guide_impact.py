"""Read a saved change-impact review for the guide. Never start analysis or generation."""
import re
import unicodedata
from collections import Counter

from ..domain.cards import card_of
from ..models import GenerationJob
from .auth import require_qa

_STORY = re.compile(r"(?:#|(?:禅道|需求|story)\s*(?:编号|id)?\s*[:：]?\s*|story(?:-?view)?-)([0-9]{1,32})(?!\d)", re.I)
_TOPIC = re.compile(r"暂缓|变更影响|影响评估|按变更.*裁剪|标准(?:测试|范围).{0,35}(?:减少|变为|变成|裁剪|缩减|降到|到\s*\d+)|裁剪.{0,16}标准测试")
_CURRENT = re.compile(r"当前|这次|本次|本条|这个|该需求|这条|这个任务|哪些|哪几|明细|清单|多少项|\d+\s*项")


def _lookup(db, owner, number, job_id):
    mine = db.query(GenerationJob).filter_by(owner=owner)
    if job_id:
        job = mine.filter_by(id=job_id).first()
        story = (card_of(job, "zentao_story") or {}).get("story") if job else None
        if story and story.get("id") is not None:
            actual = str(story["id"])
            if not number or number == actual:
                return job, actual
    if number:
        # Story titles always start with "#<id> ". Verify the actual card as well.
        matches = (mine.with_entities(GenerationJob.id, GenerationJob.updated_at)
                   .filter(GenerationJob.title.startswith(f"#{number} "))
                   .order_by(GenerationJob.updated_at.desc()).limit(2).all())
        if len(matches) == 2 and matches[0].updated_at == matches[1].updated_at:
            return None, None
        job = mine.filter_by(id=matches[0].id).first() if matches else None
        if job and str((card_of(job, "zentao_story") or {}).get("story", {}).get("id")) == number:
            return job, number
    return None, number


def _details(flows, risk, impact):
    """Match the matrix's scopeOf rule, excluding full-only items. Fail closed on old/inconsistent snapshots."""
    groups = flows["groups"]
    ratings = impact["ratings"]
    if {g["id"] for g in groups} != set(ratings) or len(groups) != len(ratings):
        return None
    items, included = [], Counter()
    for group in groups:
        key = group["id"]
        rating = ratings[key]
        if risk["ratings"][key]["minimum"] == "full":
            continue
        if rating["included"] is True:
            included[rating["category"]] += 1
        elif rating["included"] is False and rating["category"] == "暂缓" and rating["reason"]:
            items.append(dict(id=key, title=group["title"], system=group["system"],
                              priority=group["priority"], reason=rating["reason"]))
        else:
            return None
    total = sum(included.values())
    if (total != impact["total"] or len(items) != impact["deferred"]
            or total + len(items) != impact["baseline"]
            or impact["baseline"] != risk["strategies"]["standard"]["total"]):
        return None
    return items, included


def answer(db, user, question, job_id):
    text = unicodedata.normalize("NFKC", question)
    if not _TOPIC.search(text):
        return None
    numbers = set(_STORY.findall(text))
    if not numbers and not _CURRENT.search(text):
        return None
    if len(numbers) > 1:
        return dict(answer="请一次指定一个禅道研发需求编号，以免混用不同需求的审核项。")
    if not numbers and not job_id:
        return dict(answer="请在问题中写明禅道研发需求编号（如 #123），或打开对应的分析对话后再问。")
    require_qa(user, db)
    job, number = _lookup(db, user.username, next(iter(numbers), ""), job_id)
    if number is None:
        return dict(answer="有多条分析记录同时更新。请从本人对话列表打开目标任务后再问。")
    if not job:
        return dict(answer="当前账号没有可查看的对应分析记录。请核对禅道研发需求编号，或从本人对话列表打开目标任务。")
    card = card_of(job, "coverage") or {}
    flows = ((card.get("scenarios") or {}).get("flows") or {})
    risk = flows.get("risk") or {}
    impact = risk.get("impact")
    stamp = job.updated_at.strftime("%Y-%m-%d %H:%M")
    source = f"#{number} · {stamp} 更新的分析"
    if (not impact or not card.get("items") or not card.get("refinement") or card["refinement"].get("stale")
            or any(not row.get("refinement") or row["refinement"].get("stale") for row in card.get("items", []))):
        return dict(answer=f"{source}没有有效的变更影响评估。请核对分析时间，在业务流程中评估测试策略后点「分析变更影响」。本次查询未启动分析。")
    try:
        details = _details(flows, risk, impact)
    except (KeyError, TypeError, AttributeError):
        details = None
    if not details or not isinstance(card.get("revision"), int):
        return dict(answer=f"{source}的评估明细不完整或与合计不符。请回到原任务核对审核版本。")
    items, included = details
    totals = "、".join(f"{name} {count} 项" for name, count in included.items())
    reason = ("需求和已确认范围未明确涉及下列外围功能，建议在完整测试时复核。"
              if items else "本次没有暂缓项。")
    lines = [f"#{number} 标准测试 {impact['baseline']} 项 → {impact['total']} 项，暂缓 {len(items)} 项。",
             reason, f"本次纳入的项目包括{totals}。" if totals else "本次未纳入审核项。",
             "在「业务流程 → 标准测试 → 按变更影响裁剪 → 本次暂缓」查看。原本仅属完整测试的项目另计。"]
    return dict(answer="\n".join(lines), impact=dict(job_id=job.id, story=number, updated_at=stamp,
                revision=card["revision"], baseline=impact["baseline"], total=impact["total"], items=items))
