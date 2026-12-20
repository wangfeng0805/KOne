"""Exclusions are tied to the decision card for one analysis, never to the library."""
import re

from fastapi import HTTPException

from .advice import norm


def apply(action, card):
    """Resolve exclusions from the saved card, including for stale/conflicting clients."""
    questions = {q["id"]: q["question"] for q in card.get("questions", [])}
    for key, allowed in (("ignored_scopes", card.get("scope_options", [])),
                         ("ignored_question_ids", questions)):
        values = action.get(key, [])
        if not isinstance(values, list) or any(not isinstance(v, str) or v not in allowed for v in values):
            raise HTTPException(422, "忽略项与当前确认卡不符，请重新打开本次需求")
        action[key] = list(dict.fromkeys(values))

    ignored_ids = action["ignored_question_ids"]
    action["ignored_questions"] = [questions[qid] for qid in ignored_ids]
    scopes, answers = action.get("selected_scopes", []), action.get("answers", [])
    if (not isinstance(scopes, list) or any(not isinstance(s, str) for s in scopes)
            or not isinstance(answers, list) or any(not isinstance(a, dict) or not isinstance(a.get("id"), str)
                                                    for a in answers)):
        raise HTTPException(422, "确认卡范围或答案格式不正确")
    action["selected_scopes"] = [s for s in scopes if s not in action["ignored_scopes"]]
    action["answers"] = [a for a in answers if a["id"] not in ignored_ids]


def all_ignored(card, confirmed):
    offered = card.get("scope_options") or []
    return bool(offered) and all(s in confirmed.get("ignored_scopes", []) for s in offered)


def delegated_answers(action, card):
    """Preserve verified answers, require actual input for undecided items."""
    if all_ignored(card, action):
        action["answers"] = []
        return
    provided = {a["id"]: a.get("answer") for a in action["answers"]}
    if len(provided) != len(action["answers"]):
        raise HTTPException(422, "同一问题请只回答一次")
    answers = []
    for q in card["questions"]:
        key = q["id"]
        if key in action["ignored_question_ids"]:
            continue
        value = provided.get(key, card.get("_answers", {}).get(key))
        if isinstance(value, list) and all(isinstance(v, str) for v in value):
            value = "、".join(value)
        if not isinstance(value, str) or not value.strip():
            raise HTTPException(422, "请回答或忽略待决策的问题")
        options = q["options"]
        values = value.split("、") if q.get("multi") and value not in options else [value]
        if any(v not in options for v in values) or len(set(values)) != len(values):
            raise HTTPException(422, "答案与当前问题的选项不符，请重新选择")
        answers.append(dict(id=key, question=q["question"], answer=value))
    action["answers"] = answers


def terms(confirmed):
    """Guard literal matches in model output and local fallback without fuzzy topic expansion."""
    labels = set()
    for scope in confirmed.get("ignored_scopes", []):
        labels.add(norm(scope))
        heading = norm(re.split(r"[（(]", scope, maxsplit=1)[0])
        if len(heading) >= 4:
            labels.add(heading)
    for question in confirmed.get("ignored_questions", []):
        label = norm(question).rstrip("?")
        labels.add(label)
        subject = re.sub(r"^(?:是否|要不要)(?:需要)?(?:测试|覆盖|回归)?|(?:是否需要|要不要)(?:测试|覆盖|回归)?$", "", label)
        if len(subject) >= 3:
            labels.add(subject)
    return labels - {""}


def excluded(text, labels):
    if not labels:
        return False
    value = norm(text).rstrip("?")
    return any(label == value or (len(label) >= 2 and label in value) for label in labels)
