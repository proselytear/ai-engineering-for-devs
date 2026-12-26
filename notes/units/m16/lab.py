"""М16. Проверяем, к какой версии относятся два заключения."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re
from runpy import run_path
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
WORK = HERE.parents[1] / ".work" / "m16"
TASKS = ("B-self", "B-review")


def load(path):
    if path.stat().st_size > 100_000:
        raise ValueError(f"Слишком большой файл {path.name}")
    return json.loads(path.read_text(encoding="utf-8"))


def reference(target, report):
    return all(report.get(k) == target[k] for k in ("spec_rev", "commit"))


def submit(case, same_version, hand_over):
    """Проверяем оба результата до единственной передачи человеку."""
    target, reports = case["target"], case["reports"]
    if target["feature_trace_id"] != "B" or target["spec_rev"] != "B1":
        return "нужна согласованная B1"
    if not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", target["commit"]):
        return "нужен полный идентификатор коммита"
    runs = target["runs"]
    if set(runs) != set(TASKS) or len(set(runs.values())) != 2 or not all(
            isinstance(x, str) and x.strip() for x in runs.values()):
        return "нужны две разные назначенные попытки"
    if not isinstance(reports, list) or sorted(r["task_id"] for r in reports) != sorted(TASKS):
        return "нужны самопроверка и независимое ревью по одному разу"
    for r in reports:
        if r["feature_trace_id"] != target["feature_trace_id"] or r["run_id"] != runs[r["task_id"]]:
            return "другое поручение или попытка"
        if same_version(target.copy(), r.copy()) is not True:
            return f"{r['task_id']} от другой редакции или версии кода"
        if r["outcome"] != "succeeded" or not isinstance(r["answer"], str) or not r["answer"].strip():
            return "нет завершённого разбора"
    hand_over(reports)
    return ""


def exercise(label, case, rule, expected=None):
    inbox = []
    refusal = submit(case, rule, inbox.append)
    print(f"{label} | передач инженеру {len(inbox)} | {refusal or 'к рассмотрению'}")
    if expected is not None and (len(inbox) != expected or bool(refusal) != (expected == 0)):
        raise ValueError(f"{label} ожидалось передач {expected}")
    if inbox:
        for report in inbox[0]:
            print(f"  {report['task_id']} / {report['run_id']}")
    return len(inbox) == 1


def controls(rule):
    case = load(HERE / "case.json")
    exercise("Оба отчёта, включая замечание", case, rule, 1)
    other = deepcopy(case)
    other["reports"].reverse()
    other["target"]["commit"] = "d" * 40
    for report in other["reports"]:
        report["commit"] = other["target"]["commit"]
    exercise("Новый коммит, обратный порядок", other, rule, 1)
    for label, i, key, value in [
        ("Старый коммит", 1, "commit", "a" * 40),
        ("Различается последний знак коммита", 0, "commit", case["target"]["commit"][:-1] + "c"),
        ("Черновик", 0, "spec_rev", "B2"),
        ("Старая попытка", 1, "run_id", "r1"),
        ("Нет вывода", 1, "answer", " "),
        ("Проверка сорвалась", 1, "outcome", "failed"),
        ("Два авторских отчёта", 1, "task_id", "B-self"),
    ]:
        broken = deepcopy(case)
        broken["reports"][i][key] = value
        exercise(label, broken, rule, 0)
    print("К рассмотрению можно передать и найденный дефект. Код ещё не принят.")


def from_runs(commit, own, review):
    target = dict(feature_trace_id="B", spec_rev="B1", commit=commit,
                  runs=dict(zip(TASKS, (own, review))))
    reports = []
    for task, uid in target["runs"].items():
        if not re.fullmatch("[0-9a-f]{32}", uid):
            raise ValueError("Возьмите run_id из вывода packet.py")
        folder = WORK / uid
        report = load(folder / "meta.json")
        if report["task_id"] != task or report["run_id"] != uid:
            raise ValueError("Перепутаны каталоги поручений")
        request = load(folder / "request.json")
        identity = ("task_id", "run_id", "feature_trace_id", "spec_rev", "commit")
        if any(report[k] != request[k] for k in identity):
            raise ValueError(f"{task} расходится с исходным поручением в request.json")
        if report["hashes"]["prompt.txt"] != request["hashes"]["prompt.txt"]:
            raise ValueError(f"{task} относится к другому запросу")
        for file in ("prompt.txt", "answer.md"):
            path = folder / file
            if path.stat().st_size > 65536:
                raise ValueError(f"{file} больше 64 КиБ")
            data = path.read_bytes()
            if sha256(data).hexdigest() != report["hashes"][file]:
                raise ValueError(f"Файл {file} изменился после фиксации")
            if file == "answer.md":
                report["answer"] = data.decode("utf-8")
        reports.append(report)
    return dict(target=target, reports=reports)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    source = cli.add_mutually_exclusive_group()
    source.add_argument("--case", type=Path, help="Свой вариант case.json")
    source.add_argument("--pair", nargs=3, metavar=("COMMIT", "SELF_RUN", "REVIEW_RUN"))
    cli.add_argument("--student", action="store_true", help="Использовать свою rule.py")
    args = cli.parse_args()
    rule = reference
    if args.student:
        rule = run_path(str(WORK / "rule.py"))["same_version"]
    if args.case or args.pair:
        case = load(args.case) if args.case else from_runs(*args.pair)
        return 0 if exercise("Ваш вход", case, rule) else 2
    controls(rule)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, KeyError, ValueError, TypeError, AttributeError, RuntimeError, SyntaxError) as err:
        sys.exit(f"Проверка остановлена. {err}")
