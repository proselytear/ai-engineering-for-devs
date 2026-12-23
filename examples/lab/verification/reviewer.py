"""Сравнение учебных ответов с закрытым для проверяемого процесса эталоном."""
import json
from pathlib import Path


def data(name):
    return json.loads(Path(__file__).with_name(name).read_text(encoding="utf-8"))


def grade(answers):
    cases = {}
    for case in data("reviews.json"):
        key = case["id"]
        found = answers.get(key)
        if found is not None and (not isinstance(found, list) or not set(found) <= {"C2", "C3"}):
            raise ValueError(f"{key} должен содержать список кодов C2/C3 или null")
        wanted = set(case["expected"])
        cases[key] = {"expected": case["expected"], "actual": found,
                      "unanswered": found is None,
                      "missed": sorted(wanted - set(found)) if found is not None else [],
                      "false": sorted(set(found) - wanted) if found is not None else [],
                      "consequence": case["consequence"]}
    missed = sum(len(c["missed"]) for c in cases.values())
    false = sum(len(c["false"]) for c in cases.values())
    unanswered = sum(c["unanswered"] for c in cases.values())
    return {"passed": not (missed or false or unanswered), "missed": missed, "false": false,
            "unanswered": unanswered, "cases": cases}


def comparison():
    runs = {name: grade(answers) for name, answers in data("review_answers.json").items()}
    return {"source": "synthetic", "runs": runs, "decision": "keep_baseline" if
            runs["baseline"]["passed"] and not runs["candidate"]["passed"] else "manual_review"}
