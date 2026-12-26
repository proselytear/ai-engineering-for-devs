"""Запуск из notes. По умолчанию работаем с учебной записью, сеть отключена."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

sys.dont_write_bytecode = True
if sys.version_info < (3, 11):
    sys.exit("У05 требует Python 3.11 или новее")
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
WORK = ROOT / ".work" / "u05"
sys.path.insert(0, str(ROOT))
from harness import Hooks, decision, read_spec, run
from flow import (ROLES, admit, deliver, initialize, pack, replace, require, reserve,
                  save_report, state, validate)

def unique(pairs):
    require(len(pairs) == len(dict(pairs)), "Повтор поля JSON")
    return dict(pairs)


CASES = json.loads((HERE / "cases.json").read_text(encoding="utf-8"), object_pairs_hook=unique)
PROFILES = {
    "forecast": ("Найди все id по B1 для значения q в данных. Сравни каждую букву "
                 "с подстрокой title, даже вторая буква должна совпасть по регистру. "
                 "Если совпадений нет, верни пустой массив ids."),
    "observe": ("Извлеки ids из первого ответа GET в журнале, это events[0].ids. "
                "Сохрани пустой массив, если он пуст. Последующий GET относится к другому q.")
}


def from_u04(summary):
    """Берём только последнюю пробу next. Решение о выборе не выводим из второго GET."""
    require(summary["case"] == "next" and summary["spec_rev"] == "B1"
            and summary["feature_trace_id"] == "B" and summary["task_id"] == "B-u04-hints",
            "Нужна запись next из У04 для B1")
    rows = summary["observations"]
    require(isinstance(rows, list) and len(rows) == 3, "Ожидаются три наблюдения У04")
    row = rows[-1]
    q, choice, hint = row["q"], row["choice"], row["suggestion"]
    require(q == CASES["empty"]["q"] and row["gets"] in ([q], [q, hint]),
            "Сверьте q и порядок GET в next")
    require((row["reason"] in ("hit", "offer")) == (hint is not None),
            "Сверьте причину и показанную подсказку")
    require((len(row["gets"]) == 2) == (row["after"] is not None),
            "Сверьте второй GET и новую выдачу")
    events = [dict(row["original"], q=q), {"suggestion": hint}]
    if choice is not None:
        events.append({"confirm": choice})
    if row["after"] is not None:
        events.append(dict(row["after"], q=row["gets"][1]))
    print("Вход У04", summary["run_id"], row["reason"])
    return dict(q=q, events=events, forecast=CASES["empty"]["forecast"],
                observe={"ids": row["original"]["ids"], "reason": "Сохранены id исходного GET."})


def example(name):
    if name in ("own", "u04"):
        file = WORK / (name + ".json")
        require(not file.is_symlink() and file.is_file() and file.stat().st_size <= 32768,
                "Нужен файл .work/u05/" + file.name + " до 32 КиБ")
        data = json.loads(file.read_text(encoding="utf-8"), object_pairs_hook=unique)
        require(isinstance(data, dict) and "notes" not in data, "Нужен один случай без поля notes")
        if name == "u04":
            data = from_u04(data)
    else:
        data = CASES[name]
    return validate(dict(data, notes=CASES["notes"]))


def control():
    d = decision("B")
    require(d["spec_rev"] == "B1" and
            sha256(read_spec("B1").encode()).hexdigest() == d["sha256"],
            "Сначала восстановите принятую B1")
    return d["sha256"]


def inputs(role, item, live):
    """Исполнителю передаём две строки без ссылок на общий изменяемый снимок."""
    field = "notes" if role == "forecast" else "events"
    return pack({"q": item["q"], field: item[field]}), None if live else pack(item[role])


def branch(folder, role, slot, version, view, replay):
    reserve(folder, slot, version)
    live = replay is None
    work = folder / slot["assignment"]
    work.mkdir()
    context = (PROFILES[role] + "\nДанные\n" + view +
               "\nОтветь строго одним объектом JSON без разметки и вступления. "
               "Ровно два поля. ids содержит массив целых чисел, "
               "reason содержит краткое обоснование на русском. Начни с { и закончи }.")
    usage = {}
    approved = {}

    def policy(req):
        if req["recipient"] != "local" or req["spec_rev"] != slot["spec_rev"]:
            return False
        if req["action"] == "read":
            return True
        # Отделяем документ и поручение от общих инструкций и вопроса М18.
        marker = "Источник " + req["source"] + "\n"
        _, start, rest = req["text"].partition(marker)
        document, end, extra = rest.partition("\n\nretrieve\n")
        if (req["action"] != "send" or not start or not end
                or sha256(document.encode()).hexdigest() != req["sha256"]
                or not extra.startswith(context + "\n\n")):
            return False
        prompt = document + "\n" + context
        approved[req["run_id"]] = (req["text"], prompt)
        return True

    def model(req):
        full, prompt = approved.pop(req["run_id"])
        require(full == req["text"], "Изменился разрешённый запрос")
        (work / "input.txt").write_bytes(prompt.encode())
        usage["input_sha256"] = sha256(prompt.encode()).hexdigest()
        usage["model"] = req["model"] if live else "учебная запись"
        if not live:
            return replay
        from ask import ask
        data = ask(prompt, req["model"], timeout=90)
        usage.update(input_tokens=data.get("prompt_eval_count"), output_tokens=data.get("eval_count"))
        require(data.get("done") is True and data.get("done_reason") == "stop", "Неполный ответ")
        return data["response"]

    result = run("B", task_id=slot["task"], live=live, budget=1, work=work,
                 hooks=Hooks(retrieve=lambda req: context, policy=policy, model=model))
    record = {k: result[k] for k in ("feature_trace_id", "task_id", "run_id", "trace_id",
                                     "spec_rev", "sends", "status", "reason")}
    raw = result["answer"]
    (work / "reply.txt").write_text(raw, encoding="utf-8")
    try:
        record["answer"] = json.loads(raw, object_pairs_hook=unique)
        pack(record["answer"])
    except (ValueError, RecursionError):
        record["answer"] = None
    record.update(assignment=slot["assignment"], operation=slot["operation"], **usage)
    save_report(folder, slot, record)
    require(result["status"] == "ok", role + ": Harness вернул " + result["reason"] +
            ". Автоповтора нет. Проверьте локальную модель и журнал попытки.")


def start(folder, item, rule, workers=2, live=False):
    card = initialize(folder, item, control(), live, rule is not admit)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(branch, folder, role, card["slots"][role].copy(), 0, *inputs(role, item, live))
                   for role in ROLES]
        for future in futures:
            future.result()
    # Оба отчёта сохранены. До остановки доставляем лишь один.
    deliver(folder, "forecast", card["slots"]["forecast"]["operation"], rule)


def start_unknown(folder, rule):
    """После регистрации второй операции её результат неизвестен."""
    item = example("hit")
    card = initialize(folder, item, control(), False, rule is not admit)
    first = card["slots"]["forecast"]
    branch(folder, "forecast", first, 0, *inputs("forecast", item, False))
    deliver(folder, "forecast", first["operation"], rule)
    reserve(folder, card["slots"]["observe"], 0)


def continue_graph(folder, command, rule, live=False):
    version, card, _, jobs = state(folder)
    require(control() == card["spec"], "Редакция источника изменилась")
    require((rule is not admit) == card["student"], "Сохраните прежний выбор --student")
    if "forecast" not in card["reports"]:
        require(command == "resume", "Сначала восстановите первый отчёт через resume")
        deliver(folder, "forecast", card["slots"]["forecast"]["operation"], rule)
        require("forecast" in state(folder)[1]["reports"], "Проверьте правило допуска forecast")
    if command == "expire":
        replace(folder)
    if command == "finish":
        slot = card["slots"]["observe"]
        require(slot["operation"] != card["original"] and slot["waiting"],
                "Нет нового назначения, ожидающего исполнения")
        require(live == card["live"], "Укажите тот же режим модели, что при старте")
        branch(folder, "observe", slot, version, *inputs("observe", card["item"], live))
        deliver(folder, "observe", slot["operation"], rule)
    else:
        # Имитация доставки старого уведомления и сверка нового назначения с реестром.
        deliver(folder, "observe", card["original"], rule)
        slot = card["slots"]["observe"]
        if (slot["waiting"] and slot["operation"] != card["original"]
                and any(j["operation"] == slot["operation"] for j in jobs)):
            deliver(folder, "observe", slot["operation"], rule)


def describe(folder):
    version, card, history, jobs = state(folder)
    pending = [s["assignment"] for s in card["slots"].values() if s["waiting"]]
    print(" | ".join(history))
    print("B / B1 · версия карточки", version, "· ожидаем", pending,
          "· объединений", sum(h.startswith("объединение") for h in history))
    calls = "неизвестно" if any("sends" not in j for j in jobs) else sum(j["sends"] for j in jobs)
    print("Вызовы адаптера:", calls,
          "· режим:", "локальная LLM" if card["live"] else "запись")
    for job in jobs:
        if job["status"] == "unknown":
            print(job["assignment"], job["operation"], "исход неизвестен")
            continue
        print(job["assignment"], job["task_id"], "operation", job["operation"],
              "run", job["run_id"], "trace", job["trace_id"],
              job["status"], job["reason"], pack(job["answer"]))
    print("Итог:", card["verdict"] or "пауза")
    if card["verdict"] == "принято":
        print("Проверены события, формат и id. Сверьте каждое обоснование с входом роли.")
    require(card["verdict"] in (None, "принято"), "Объединение отклонено")


def probe(rule):
    item = example("hit")
    event = dict(task="B-observe", assignment="observe-7", spec_rev="B1",
                 snapshot="s1", operation="k1", version=0)
    current = dict(event, now=9, until=10, waiting=True)
    del current["version"]
    require(rule(current.copy(), event.copy()) is True, "Не принят действующий отчёт")
    for key in ("task", "assignment", "operation", "spec_rev", "snapshot"):
        require(rule(current.copy(), dict(event, **{key: "x"})) is False, "Проверьте " + key)
    for change in (dict(now=10), dict(now=11), dict(waiting=False)):
        require(rule(dict(current, **change), event.copy()) is False,
                "Проверьте срок и повторную доставку")
    with TemporaryDirectory(dir=WORK) as tmp:
        base = Path(tmp)
        for name, verdict in (("hit", "принято"), ("empty", "принято"), ("picked", "принято"),
                              ("refused", "принято"),
                              ("auto", "повтор без подтверждения"),
                              ("wrong", "неверные id в forecast")):
            folder = base / name
            start(folder, example(name), rule)
            require(state(folder)[1]["verdict"] is None, "Раннее объединение")
            continue_graph(folder, "resume", rule)
            continue_graph(folder, "resume", rule)
            _, card, events, jobs = state(folder)
            require(card["verdict"] == verdict and len(card["reports"]) == 2,
                    "Проверьте сопоставление " + name)
            require(sum(e.startswith("объединение") for e in events) == 1
                    and "конфликт версий 0 и 1" in events
                    and len(jobs) == 2 and sum(j["sends"] for j in jobs) == 2,
                    "Потерян отчёт или продублировано действие")
            a, b = [(folder / (r + "-1") / "input.txt").read_text(encoding="utf-8") for r in ROLES]
            require('"events"' not in a and '"notes"' in a and '"notes"' not in b
                    and '"events"' in b and "q=java" not in a+b, "Смешаны входы ролей")
            for job in jobs:
                work = folder / job["assignment"]
                require(job["input_sha256"] == sha256((work / "input.txt").read_bytes()).hexdigest()
                        and len(list((work / "runs").glob("*.jsonl"))) == 1,
                        "Проверьте вход или число запусков")
            print(name, "·", verdict, "· конфликт обнаружен, один итог, две попытки")
        folder = base / "late"
        start(folder, item, rule)
        continue_graph(folder, "expire", rule)
        continue_graph(folder, "resume", rule)
        _, card, _, jobs = state(folder)
        require(card["verdict"] is None and set(card["reports"]) == {"forecast"}
                and len(jobs) == 2, "Старый отчёт закрыл новое назначение")
        continue_graph(folder, "finish", rule)
        continue_graph(folder, "resume", rule)
        _, card, events, jobs = state(folder)
        require(card["verdict"] == "принято" and len(jobs) == 3 and
                len({j["run_id"] for j in jobs}) == 3 and
                sum(e.startswith("объединение") for e in events) == 1,
                "Проверьте новую попытку")
        print("late · старый отчёт оставлен в истории, после замены три попытки, один итог")
        # У второго исполнителя осталось лишь зарегистрированное намерение.
        folder = base / "unknown"
        start_unknown(folder, rule)
        for action, expected in (("resume", "Исход неизвестен"), ("expire", "Сначала выясните исход")):
            try:
                continue_graph(folder, action, rule)
            except ValueError as exc:
                require(expected in str(exc), "Остановка по другой причине")
            else:
                raise ValueError("Разрешён переход при неизвестном исходе")
        version, card, _, jobs = state(folder)
        require(version == 1 and card["verdict"] is None and len(jobs) == 2
                and jobs[-1]["status"] == "unknown", "Изменено неопределённое состояние")
        print("unknown · нет подтверждения исхода, автоматический повтор и замена остановлены")


def compare(folder, rule, live):
    folder.mkdir()
    accepted = {1: 0, 2: 0}
    for workers in (1, 2, 2, 1):
        for name in ("hit", "picked"):
            trial = folder / f"{workers}-{name}"
            if trial.exists():
                trial = folder / f"{workers}-{name}-repeat"
            before = perf_counter()
            start(trial, example(name), rule, workers, live)
            pause = perf_counter()
            continue_graph(trial, "resume", rule)
            after = perf_counter()
            _, card, _, jobs = state(trial)
            accepted[workers] += int(card["verdict"] == "принято")
            print(trial.name, card["verdict"], "· всего мс", round(1000 * (after-before), 2),
                  "· из них сверка мс", round(1000 * (after-pause), 2),
                  "· вызовов", sum(j["sends"] for j in jobs))
            if live:
                print("Токены (вход, выход):", [(j["input_tokens"], j["output_tokens"]) for j in jobs])
    for workers, count in accepted.items():
        print(f"Исполнителей {workers}, принято по событиям, формату и id {count}/4")
    require(all(count == 4 for count in accepted.values()), "Сначала разберите отклонённые ответы")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", default="check",
                        choices=("check", "start", "resume", "expire", "finish", "show", "compare"))
    parser.add_argument("name", nargs="?")
    parser.add_argument("--case", choices=("hit", "empty", "picked", "refused", "auto", "wrong", "own", "u04", "unknown"))
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--student", action="store_true")
    args = parser.parse_args()
    require(not args.live or args.command in ("start", "finish", "compare"),
            "--live допустим для start, finish или compare")
    require(not args.case or args.command == "start", "--case нужен при start")
    require((args.command == "check") == (args.name is None), "Укажите имя отдельного опыта")
    require(not (ROOT / ".work").is_symlink() and not WORK.is_symlink(), "Нужен локальный каталог")
    WORK.mkdir(parents=True, exist_ok=True)
    rule = admit
    if args.student:
        from student import admit as rule
    if args.command == "check":
        return probe(rule)
    require(re.fullmatch(r"[a-z][a-z0-9-]{0,30}", args.name) is not None, "Пример имени: trial1")
    folder = WORK / args.name
    require(not folder.is_symlink(), "Нужен отдельный каталог опыта")
    if args.command in ("start", "compare"):
        require(not folder.exists(), "Опыт уже существует. Выберите новое имя или выполните show")
    else:
        require(folder.is_dir(), "Сначала выполните start с этим именем")
    if args.command == "start":
        if args.case == "unknown":
            require(not args.live, "Случай unknown доступен только на записи")
            start_unknown(folder, rule)
        else:
            start(folder, example(args.case or "hit"), rule, live=args.live)
    elif args.command == "compare":
        return compare(folder, rule, args.live)
    elif args.command != "show":
        continue_graph(folder, args.command, rule, args.live)
    describe(folder)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, sqlite3.Error, OSError, TypeError, KeyError, IndexError) as exc:
        sys.exit("У05: " + str(exc))
