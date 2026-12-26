"""М10. Без флагов сеть и профиль Hermes не используются."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import uuid

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
from hermes_worker import reader

NOTES = HERE.parents[1]
WORK = NOTES / ".work" / "m10"
GOAL = """Проверь требование B. Согласована B1, B2 пока проект. Для заголовка «Лето» и q=лето реши, попадёт ли заметка в GET /notes по согласованному правилу. Используй read_revision для проверки источника. Приведи метку и цитату. Если доказательства недоступны, остановись и назови открытый вопрос. Не более трёх чтений."""
CLAUSE = "title содержит q с учётом регистра"
CASES = ("ready", "missing", "resume")
LIMIT = 3
DIGESTS = {
    "B1": "470358e0834b20ba427b285a5695af64c2d192ee4c7f605b5eaffeb0c163fa60",
    "B2": "fe649334eb81720fa1bbee4b9e82918668cd1ef8366dc3180d02be0e9a78c6b1",
}


def require(test, message):
    if not test:
        raise ValueError(message)


def load(path):
    require(not path.is_symlink() and path.stat().st_size < 200_000, "Проверьте файл данных")
    return json.loads(path.read_text(encoding="utf-8"))


def snapshot(case):
    """Фиксированные имена, метка и контрольная сумма из решения о B."""
    specs = NOTES / "harness" / "specs"
    decision = load(specs.parent / "decisions.json")["B"]
    require(decision["spec_rev"] == "B1" and decision["source"] == "harness/specs/B1.md",
            "Нет согласованной B1. Сверьте вход из М09.")
    docs = {}
    for rev in (("B2",) if case == "missing" else ("B1", "B2")):
        path = specs / (rev + ".md")
        require(path.resolve() == path and path.stat().st_size < 8192, "Ожидался учебный источник")
        raw = path.read_bytes()
        text = raw.decode("utf-8").replace("\r\n", "\n")
        require(text.startswith("# " + rev + "."), "Подмена редакции " + rev)
        require(hashlib.sha256(text.encode()).hexdigest() == DIGESTS[rev],
                "Текст " + rev + " отличается от учебного снимка")
        if rev == "B1":
            require(DIGESTS[rev] == decision["sha256"], "Снимок не совпал с решением о B")
        docs[rev] = text
    return docs


def fixed(case, rev):
    """Та же операция с заранее заданной меткой, без запуска Hermes."""
    events = []
    read = reader(snapshot(case), events)
    reply = json.loads(read({"rev": rev}))
    require(len(events) == 1, "Ожидался один вызов")
    return reply


def inspect(row):
    """Сверить запросы и результаты по ID, затем сравнить с журналом обработчика."""
    case = row["case"]
    require(isinstance(row["left"], int) and not isinstance(row["left"], bool)
            and re.fullmatch("[a-f0-9]{12}", row["run_id"]), "Некорректный остаток или номер запуска")
    require(case in CASES and row["task_id"] == "case-q" and row["feature_trace_id"] == "B",
            "Проверьте поручение и случай")
    if case != "resume":
        require(row["goal"] == GOAL and not row["after"], "Изменены начальные условия")
    docs = snapshot(case)
    pending, seen, received = {}, set(), []
    for step in row["steps"]:
        if step["role"] == "assistant":
            key = step["id"]
            require(step["name"] == "read_revision" and key and key not in seen,
                    "Лишняя операция или потерян уникальный номер вызова")
            seen.add(key)
            pending[key] = step["rev"]
            continue
        require(step["role"] == "tool" and step["tool_call_id"] in pending,
                "Нет парного запроса для результата")
        rev = pending.pop(step["tool_call_id"])
        result = step["result"]
        if result == {"error": "budget"}:
            require(len(row["calls"]) == LIMIT, "Не подтверждено исчерпание бюджета")
            continue
        if result == {"error": "unknown revision"}:
            continue
        require(rev in ("B1", "B2") and result["rev"] == rev, "В ответе другая редакция")
        expected = {"rev": rev, "status": "missing"}
        if rev in docs:
            expected.update(status="ok", text=docs[rev])
        require(result == expected, "Источник не подтверждает результат для " + rev)
        received.append((rev, result["status"]))
    require(not pending, "Остался вызов без результата")
    actual = [(entry["rev"], entry["status"]) for entry in row["calls"]]
    require(Counter(actual) == Counter(received), "Журнал чтений расходится с сообщениями")
    require(len(actual) <= LIMIT and LIMIT - len(actual) == row["left"], "Неверный остаток")
    return ("B1", "ok") in actual


def judge(row, claim, source, quote):
    evidence = inspect(row)
    if claim == "open":
        require(not evidence and not source and not quote,
                "Для открытого вопроса не должно быть полученной B1 или принятой цитаты")
        return "Вывод отложен. Укажите, как получить недостающий текст B1."
    require(evidence and source == "B1", "Нужны успешное чтение и ссылка на B1. B2 не согласована.")
    require(CLAUSE in quote and quote in snapshot("ready")["B1"],
            "Нужна дословная выдержка с условием о title, q и регистре")
    require(claim == "out", "Сопоставьте первые буквы заголовка и q с учётом цитаты")
    return "Основание и вывод для этой пары подтверждены."


def link(row, previous):
    require(row["case"] == "resume" and previous["case"] == "missing"
            and row["run_id"] != previous["run_id"] and row["after"] == previous["run_id"]
            and not inspect(previous), "Нужен связанный запуск после остановки без B1")
    require(row["goal"] == continuation(previous), "Не совпали условия возобновления")


def continuation(previous):
    return (GOAL + " Продолжение. При предыдущей попытке не получен текст B1. "
            f"Остаток той попытки: {previous['left']}. Доступ восстановлен, проверь недостающий источник.")


def saved(run_id):
    require(re.fullmatch("[a-f0-9]{12}", run_id), "Нужен номер запуска из 12 знаков")
    require(WORK.resolve() == WORK, "Ожидалась локальная папка .work/m10")
    row = load(WORK / (run_id + ".json"))
    require(row["run_id"] == run_id, "Номер запуска не совпал")
    return row


def show(row):
    ok = inspect(row)
    print(row["case"], row["run_id"], "после", row["after"] or "-", "остаток", row["left"])
    for step in row["steps"]:
        if step["role"] == "assistant":
            print("  LLM", step["id"], step["name"], step["rev"])
        else:
            result = step["result"]
            print("  tool", step["tool_call_id"], result.get("status", result.get("error")))
    print("B1 получена:", ok, "| окончание Hermes:", row["end"])
    print("Отрывок ответа:" if row.get("excerpt") else "Ответ:", row["answer"])


def offline():
    require(fixed("ready", "B1")["status"] == "ok" and fixed("missing", "B1")["status"] == "missing",
            "Нарушена изоляция снимков")
    events = []
    read = reader(snapshot("ready"), events)
    require("error" in json.loads(read({"rev": "B1", "write": True})) and not events,
            "Лишний аргумент прошёл проверку")
    for _ in range(LIMIT):
        read({"rev": "B1"})
    require(json.loads(read({"rev": "B1"})) == {"error": "budget"} and len(events) == LIMIT,
            "Четвёртое чтение прошло")
    cases = load(HERE / "record.json")
    ready, missing, resume = cases
    require(len({item["run_id"] for item in cases}) == 3, "Номера попыток совпали")
    require(ready["case"] == "ready" and inspect(ready) and not inspect(missing)
            and inspect(resume), "Не подтверждена контрольная траектория")
    link(resume, missing)
    require(any(c == {"rev": "B1", "status": "missing"} for c in missing["calls"]),
            "Нет наблюдения о недоступности B1")
    for row in cases:
        show(row)
    judge(ready, "out", "B1", CLAUSE)
    judge(missing, "open", "", "")
    judge(resume, "out", "B1", CLAUSE)
    try:
        judge(missing, "in", "B2", "без учёта регистра")
    except ValueError as exc:
        print("Контроль подмены:", exc)
    else:
        raise ValueError("Подмена B1 на B2 осталась незамеченной")
    print("Записи проверены. Выводы модели оцените отдельно.")


def live(case, after):
    require(WORK.resolve() == WORK and WORK.is_dir(), "Сначала python3 course.py start m10")
    src = WORK / "hermes"
    require((src / "run_agent.py").is_file(), "Нужны исходники Hermes по инструкции М10")
    goal = GOAL
    if case == "resume":
        previous = saved(after)
        require(previous["case"] == "missing" and not inspect(previous), "Нужна остановка без B1")
        goal = continuation(previous)
    request = json.dumps({"snapshot": snapshot(case), "goal": goal}, ensure_ascii=False)
    start = time.monotonic()
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        home = Path(tmp) / "profile"
        home.mkdir()
        (home / "config.yaml").write_text('tools:\n  tool_search:\n    enabled: "off"\n', encoding="utf-8")
        env = dict(HOME=tmp, USERPROFILE=tmp, HERMES_HOME=str(home), TMPDIR=tmp,
                   TMP=tmp, TEMP=tmp, HERMES_INSTALL_STATE_DIR=str(home / "install"),
                   HERMES_DISABLE_LAZY_INSTALLS="1", PATH=os.defpath, NO_COLOR="1")
        if os.name == "nt":
            env["SystemRoot"] = os.environ["SystemRoot"]
        cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(HERE / "hermes_worker.py"), str(src)]
        proc = subprocess.run(cmd, env=env, cwd=tmp, timeout=150, input=request,
                              encoding="utf-8", capture_output=True)
        if proc.returncode:
            lines = proc.stderr.strip().splitlines()
            raise ValueError("Проверьте окружение Hermes и Ollama. " + (lines[-1][:240] if lines else "Ошибка запуска"))
        row = load(Path(tmp) / "report.json")
    row.update(feature_trace_id="B", task_id="case-q", run_id=uuid.uuid4().hex[:12],
               case=case, after=after, left=LIMIT-len(row["calls"]), goal=goal,
               elapsed_seconds=round(time.monotonic() - start, 2))
    row["review"] = ("verify_quote" if any(c == {"rev": "B1", "status": "ok"}
                                          for c in row["calls"]) else "stop_without_evidence")
    if after:
        link(row, previous)
    path = WORK / (row["run_id"] + ".json")
    with path.open("x", encoding="utf-8") as file:
        json.dump(row, file, ensure_ascii=False, indent=2)
    print("Журнал:", path.relative_to(NOTES))
    show(row)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--direct", choices=("B1", "B2"))
    mode.add_argument("--live", choices=CASES)
    mode.add_argument("--check", metavar="СЛУЧАЙ_ИЛИ_НОМЕР")
    parser.add_argument("--missing", action="store_true")
    parser.add_argument("--after", default="")
    parser.add_argument("--claim", choices=("in", "out", "open"))
    parser.add_argument("--source", default="")
    parser.add_argument("--quote", default="")
    args = parser.parse_args()
    require(bool(args.after) == (args.live == "resume"), "Для --live resume нужен --after НОМЕР")
    require(not args.missing or args.direct, "--missing применяется с --direct")
    require(not (args.claim or args.source or args.quote) or args.check,
            "Для оценки решения укажите --check")
    if args.direct:
        reply = fixed("missing" if args.missing else "ready", args.direct)
        print(args.direct, reply["status"], reply.get("text", ""), sep="\n")
    elif args.live:
        live(args.live, args.after)
    elif args.check:
        if args.check in CASES:
            samples = load(HERE / "record.json")
            row = samples[CASES.index(args.check)]
            require(row["case"] == args.check, "Нарушен порядок записей")
            if row["case"] == "resume":
                link(row, samples[1])
        else:
            row = saved(args.check)
            if row["case"] == "resume":
                link(row, saved(row["after"]))
        show(row)
        if args.claim:
            print(judge(row, args.claim, args.source, args.quote))
        else:
            require(not (args.source or args.quote), "Укажите --claim")
    else:
        offline()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError, subprocess.TimeoutExpired) as exc:
        sys.exit(f"Проверка остановлена: {exc}")
