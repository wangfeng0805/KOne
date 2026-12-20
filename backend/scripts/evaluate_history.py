"""Local regression probes for historical case comparison. No DB, network or source text output."""
from collections import defaultdict
from pathlib import Path
import json
import os
import sys


def evaluate(source):
    from app.services.importer import parse_steps, read_rows
    from app.services.advice import comparison, norm
    groups = defaultdict(list)
    rows = read_rows(source.name, source.read_bytes())
    for row in rows:
        steps = parse_steps(row.get("steps",""), row.get("expected",""))
        if not row.get("title") or not steps or not all(
            norm(s["step"]) and norm(s["expected"]) for s in steps
        ):
            continue
        groups[row.get("module","")].append(dict(title=row["title"], steps=steps,
                                                precondition=row.get("precondition","")))
    chosen = []
    while len(chosen)<40 and any(groups.values()):
        for group in groups.values():
            if group and len(chosen)<40:
                chosen.append(group.pop(0))
    if not chosen:
        raise ValueError("未找到含完整步骤和预期的样本")
    counts = defaultdict(int)
    for row in chosen:
        changed = [s.copy() for s in row["steps"]]
        changed[0]["expected"] = "模拟修订后的结果"
        probes = [
            ("unchanged",row,row,"复用"),
            ("changed_expectation",dict(row,steps=changed),row,"补充"),
            ("missing_steps",row,dict(row,steps=[]),"补充"),
            ("different_module",dict(row,module_name="甲"),dict(row,module_name="乙"),"新增"),
        ]
        for name,query,reference,expected in probes:
            result = comparison(query,reference)
            counts[name] += int(bool(result) and result[1]==expected)
    print(json.dumps(dict(rows=len(rows),samples=len(chosen),passed=counts)))
    return all(n==len(chosen) for n in counts.values())


if __name__ == "__main__":
    backend = Path(__file__).resolve().parents[1]
    sys.path.insert(0,str(backend))
    os.environ["KASIQA_TEST_MODE"] = "1"
    if not evaluate(Path(sys.argv[1]) if len(sys.argv)>1 else backend.parent/"data/zentao_cases.xlsx"):
        raise SystemExit(1)
