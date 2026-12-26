"""Run from notes. Only explicit --http observations touch the local Notes API."""
import argparse
from copy import deepcopy
from http.client import HTTPException
import json
from pathlib import Path
import random
import re
import sys

sys.dont_write_bytecode = True
if sys.version_info < (3, 11):
    sys.exit("Нужен Python 3.11 или новее. Используйте подходящую команду python3.")
HERE = Path(__file__).resolve().parent
NOTES = HERE.parents[1]
WORK = NOTES / ".work" / "u08"
sys.path.insert(0, str(NOTES))

from harness import Hooks, read_spec, run
from sender import Boundary, s1, s2, target

METHOD = ("Для B1 сверь намерение с путём отправки той же попытки. "
          "Сравни с прямым запросом на тех же данных. Если записи нет, оставь причину открытой.")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def dump(value):
    return json.dumps(value, ensure_ascii=False, indent=2)


def store(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as file:
        file.write((value if isinstance(value, str) else dump(value)) + "\n")


def validate_case(case):
    notes = case["notes"]
    require([n["id"] for n in notes] == [1, 2] and
            re.fullmatch("[A-Za-z]+", case["q"]), "Проверьте id и учебную подстроку.")
    actual = [n["id"] for n in notes if case["q"] in n["title"]]
    require(len(actual) == 1 and actual == case["expected"], "Сверьте ожидание с B1.")


def result_matches(row, path, ids, sender):
    wire, reply = row.get("wire"), row["reply"]
    return bool(wire and wire.get("span_id") and wire["span_id"] == reply["span_id"]
                and wire["sender"] == sender and wire["path"] == path
                and reply["status"] == 200 and reply["ids"] == ids
                and all(type(i) is int for i in reply["ids"]))


def controls_ok(case, rows, sender):
    return (len(rows) == 2 and
            result_matches(rows[0], target(case["q"]), case["expected"], sender) and
            result_matches(rows[1], "/notes", [1, 2], sender) and
            rows[0]["wire"]["span_id"] != rows[1]["wire"]["span_id"])


def evidence(row):
    wire = row.get("wire")
    if wire and all(wire.get(key) and wire[key] == row["reply"].get(key)
                    for key in ("run_id", "trace_id", "span_id")):
        return wire.get("path") or None
    return None


def verdict(expected, observed):
    if observed is None:
        return "unknown"
    return "match" if expected == observed else "changed"


def trials(case, before, after):
    """Omission from the record differs from omission in a recorded request."""
    missing = deepcopy(before)
    del missing["wire"]
    crossed = deepcopy(before)
    crossed["wire"] = after[0]["wire"]
    path = target(case["q"])
    return [
        ("incident", path, before, "changed"),
        ("incomplete", path, missing, "unknown"),
        ("another_attempt", path, crossed, "unknown"),
        ("filtered", path, after[0], "match"),
        ("plain", "/notes", after[1], "match"),
    ]


def offline(cases):
    require(set(cases) == {"api", "other"}, "Нужны два набора контрольных данных.")
    require("с учётом регистра" in read_spec("B1"), "Проверьте источник B1.")
    for name, case in cases.items():
        validate_case(case)
        edge = Boundary(case)
        edge.bind({"run_id": "before", "trace_id": "first"})
        before = edge.dispatch(s2, case["q"])
        edge.bind({"run_id": "after", "trace_id": "second"})
        after = [edge.dispatch(s1, q) for q in (case["q"], None)]
        require(controls_ok(case, edge.controls(), "direct"), "Не прошёл прямой контроль.")
        require(result_matches(before, "/notes", [1, 2], "S2"), "Сбой не воспроизвёлся.")
        require(controls_ok(case, after, "S1"), "Не пройден контроль восстановления.")
        for label, expected, row, truth in trials(case, before, after):
            require(verdict(expected, evidence(row)) == truth, f"{name}: {label}")
        require(not same_attempt(before["reply"], after),
                "Чужая пара отправки и ответа прошла под другим запуском.")
        for field, value in (("ids", [1, 2]), ("status", 400)):
            bad = deepcopy(after)
            bad[0]["reply"][field] = value
            require(not controls_ok(case, bad, "S1"), "Принят неверный ответ.")
        require(not controls_ok(case, after, "S2"), "Принята иная версия.")
        print(f"{name}: две версии, прямой контроль и пять случаев сверены. Офлайн.")


def with_harness(folder, task, case, review=None, memory=None):
    """The harness selects and authorises B1. The model hook here is a replay."""
    seen = {}

    def replay(req):
        seen["rule_sent"] = read_spec("B1") in req["text"]
        if memory is not None:
            seen["hint_sent"] = METHOD in req["text"]
        return "Учебная запись. Проверить разные варианты регистра на фиксированных данных."

    hooks = Hooks(retrieve=lambda req: f"Контроль B1, q={case['q']}.",
                  model=replay, review=review, memory=memory)
    result = run("B", hooks=hooks, task_id=task, work=folder)
    require(result["spec_rev"] == "B1" and result["feature_trace_id"] == "B"
            and result["reads"] == result["sends"] == 1 and seen.get("rule_sent"),
            "Harness не передал B1 с правилом. Проверьте согласованную редакцию.")
    if review is None:
        require(result["status"] == "ok", "Harness остановился до проверки отправителя.")
    return {**seen, **{k: result[k] for k in ("feature_trace_id", "spec_rev", "task_id",
                                              "run_id", "trace_id", "status", "reason")}}


def prompt(case, packet, reveal=False, include_wire=False):
    """Allowlist the synthetic evidence. The model has no executable commands."""
    def reply(row):
        return {key: row["reply"][key] for key in ("span_id", "status", "ids")}

    def wire(row):
        if not row.get("wire"):
            return None
        return {key: row["wire"].get(key) for key in ("span_id", "path", "sender")}

    summary = {"run_id": packet["run_id"], "requested_q": case["q"],
               "titles": [n["title"] for n in case["notes"]],
               "client": reply(packet["request"])}
    if reveal:
        controls = [dict(wire=wire(row), reply=reply(row)) for row in packet["controls"]]
        summary.update(rule_sent=packet["rule_sent"], controls=controls)
        if include_wire:
            summary["wire"] = wire(packet["request"])
    return ("Разбери учебный инцидент. B1 ищет подстроку в title с учётом регистра. "
            "Позиции заголовков соответствуют id 1 и 2. Без q выдаются обе записи. "
            "requested_q задаёт намерение. client показывает ответ. Если поля даны, "
            "rule_sent означает наличие правила в запросе к модели, controls содержит "
            "независимые прямые проверки. У отправки wire и её ответа один span_id. "
            "Сопоставь потерю условия в контексте, изменение запроса при отправке "
            "и ошибку фильтра. Для каждой версии назови прогноз и нужную запись. "
            "Отдели факты от догадок. Назови поля. Уложись в 120 слов. "
            "Не предлагай менять систему. Доступны только данные ниже.\n"
            + dump(summary))


def observe(case, folder, edge, task, mode):
    path = folder / "incident.json"
    require(not path.exists(), "Наблюдение уже есть. Продолжите с trace или выберите новый --session.")
    identity = with_harness(folder, task, case)
    edge.bind(identity)
    controls = edge.controls()
    row = edge.dispatch(s2, case["q"])
    packet = dict(**identity, mode=mode, request=row, controls=controls)
    store(path, packet)
    brief = prompt(case, packet, False)
    store(folder / "question.txt", brief)
    print(brief)


def same_attempt(attempt, rows):
    for row in rows:
        # A missing wire can still be inspected but cannot authorise recovery.
        for part in (row["reply"], row.get("wire")):
            if part is not None and any(part.get(k) != attempt[k] for k in ("run_id", "trace_id")):
                return False
    return True


def verify_origin(folder, attempt, rows):
    require(same_attempt(attempt, rows), "Чужая или неполная запись. Повторите с новым --session.")
    run_id = attempt["run_id"]
    require(re.fullmatch("[0-9a-f]{32}", run_id), "Проверьте run_id.")
    log = folder / "runs" / (run_id + ".jsonl")
    require(log.is_file(), "Нет журнала попытки в этом сеансе. Проверьте --session.")
    events = log.read_text(encoding="utf-8").splitlines()
    require(events, "Журнал попытки пуст.")
    end = json.loads(events[-1])
    require(end["event"] == "finish" and end["status"] == "ok" and
            all(end[k] == attempt[k] for k in ("task_id", "run_id", "trace_id", "spec_rev")),
            "Попытка расходится с журналом сеанса.")


def load_incident(folder, task, mode):
    packet = read(folder / "incident.json")
    require(packet["task_id"] == task and packet["mode"] == mode and
            packet["feature_trace_id"] == "B" and packet["spec_rev"] == "B1",
            "Не та задача, режим или редакция.")
    verify_origin(folder, packet, [packet["request"], *packet["controls"]])
    return packet


def valid_incident(packet, case):
    require(packet["run_id"] and packet["trace_id"] and packet["status"] == "ok",
            "Нет успешной попытки Harness с идентификаторами.")
    require(packet["rule_sent"] is True, "Передача условия не подтверждена.")
    require(controls_ok(case, packet["controls"], "direct"),
            "Прямой контроль B1 не пройден. Проверьте данные и версию приложения.")
    require(result_matches(packet["request"], "/notes", [1, 2], "S2"),
            "Для этого перехода нужна полная запись действия S2 и его результата.")
    require(all(row["wire"]["span_id"] != packet["request"]["wire"]["span_id"]
                for row in packet["controls"]), "Контроль совпал с проверяемым вызовом.")


def recover(case, packet, folder, edge, approve):
    require(approve == "S1", "Без явного решения --approve S1 переход запрещён.")
    valid_incident(packet, case)
    path = folder / "recovery.json"
    require(not path.exists(), "Возврат уже записан. Проверьте его через eval.")
    fresh = with_harness(folder, packet["task_id"], case)
    edge.bind(fresh)
    require(controls_ok(case, edge.controls(), "direct"), "Изменился прямой контроль. Стоп.")
    rows = [edge.dispatch(s1, q) for q in (case["q"], None)]
    print(dump(rows))
    require(controls_ok(case, rows, "S1"), "Контроль S1 не пройден. Остановите изменения.")
    store(path, dict(**fresh, parent_run=packet["run_id"], mode=packet["mode"], requests=rows))
    print("S1 проверена в данной копии. Новая попытка:", fresh["run_id"])


def regression(case, packet, after, folder):
    """Replay the actual observation as one known pair, outside the held-out data."""
    sys.path.insert(0, str(NOTES / "units" / "m17"))
    from pairs import collect, parse, visible
    clean = after["requests"][0]["reply"]
    symptom = packet["request"]["reply"]
    group = {"q": case["q"], "notes": case["notes"],
             "expected": [clean["status"], clean["ids"]],
             "altered": [symptom["status"], symptom["ids"]]}
    results = {}
    for row in collect([group], "copy", folder, visible, random.Random(8)):
        calls = row["calls"]
        require(len(calls) == 2 and all(c["status"] == "ok" for c in calls),
                "Сбой повторной оценки М17. Проверьте доступность B1.")
        name = row["version"] + "/" + row["field"]
        answer = parse(calls[-1]["answer"])
        expected = row["field"] == "expected" or row["version"] == "H0"
        require(answer and answer.get("accept") is expected,
                "Изменился контрольный прогноз М17. Сверьте правила показа ответа.")
        results[name] = {"accept": answer["accept"], "why": answer["why"],
                         "runs": [c["run_id"] for c in calls]}
    require(len(results) == 4, "М17: неполная пара режимов.")
    print("М17, имитация copy. Принят искажённый ответ:",
          {v: results[v + "/altered"]["accept"] for v in ("H0", "H1")})
    return {"case": group, "simulation": results}


def remember_method(case, packet, after, folder):
    """Local B1 document with M15's access rule. No connection to a database."""
    from units.m15.adapter import Access, permit
    path = folder / "method.json"
    record = {"spec_rev": "B1", "method": METHOD, "scope": "local",
              "sources": [packet["run_id"], after["run_id"]]}
    if not path.exists():
        store(path, record)
    access = Access()

    def recall(req):
        if (req["action"] != "memory" or req["feature_trace_id"] != "B"
                or req["spec_rev"] != "B1" or req["recipient"] != "local"
                or req["text"] != read_spec("B1") or req["role"] != "reader"
                or not permit(access.actor, access.bank, access.active)):
            return ""
        require(read(path) == record, "Проверьте источник и содержание приёма.")
        return METHOD

    for active in (True, False):
        access.active = active
        run_info = with_harness(folder, "u08-recall", case, memory=recall)
        require(run_info["hint_sent"] is active, "Проверьте доступ к локальной памяти М15.")
        print("М15, доступ", active, "приём в контексте", run_info["hint_sent"])


def evaluate(case, packet, folder, student, remember=False):
    valid_incident(packet, case)
    after = read(folder / "recovery.json")
    verify_origin(folder, after, after["requests"])
    require(after["parent_run"] == packet["run_id"] and after["status"] == "ok"
            and after["run_id"] and after["trace_id"] and
            after["run_id"] != packet["run_id"] and after["trace_id"] != packet["trace_id"]
            and all(after[k] == packet[k] for k in ("mode", "feature_trace_id", "task_id",
                                                     "spec_rev", "rule_sent"))
            and controls_ok(case, after["requests"], "S1"),
            "Для Evals нужны две связанные попытки и два проверенных ответа S1.")
    require(all(r["wire"]["span_id"] != packet["request"]["wire"]["span_id"]
                for r in after["requests"]), "Повторно использована отправка из инцидента.")
    compare = verdict
    if student:
        from student import compare
    report = []
    for label, expected, row, truth in trials(case, packet["request"], after["requests"]):
        observed = evidence(row)
        labels = []

        def review(result):
            labels.append(compare(expected, observed))
            return labels[-1] == "match"

        check = with_harness(folder, "u08-" + label, case, review)
        status = "ok" if truth == "match" else "denied"
        require(labels == [truth] and check["status"] == status and
                (status == "ok" or check["reason"] == "review"),
                f"{label}: проверьте compare в units/u08/student.py и Hooks.review. Получено {labels!r}.")
        report.append({"case": label, "expected_path": expected, "sent_path": observed,
                       "expected_label": truth, "actual_label": labels[0],
                       "source_span": row["reply"]["span_id"], "check_run": check["run_id"]})
        print(label, labels[0], status)
    name = "student" if student else "reference"
    out = folder / ("eval-" + name + "-" + report[0]["check_run"] + ".json")
    store(out, {"spec_rev": "B1", "incident": packet["run_id"],
                "recovery": after["run_id"], "results": report,
                "m17": regression(case, packet, after, folder)})
    print(out.name)
    if remember:
        remember_method(case, packet, after, folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", nargs="?", choices=("observe", "trace", "recover", "eval", "pair"))
    parser.add_argument("--other", action="store_true", help="второй набор")
    parser.add_argument("--http", action="store_true", help="набор локального GET вместо симуляции")
    parser.add_argument("--approve", choices=["S1"])
    parser.add_argument("--student", action="store_true")
    parser.add_argument("--remember", action="store_true", help="сохранить локально проверенный приём")
    parser.add_argument("--session", default="first", help="имя повтора без перезаписи")
    parser.add_argument("--from-u07", action="store_true")
    args = parser.parse_args()
    require(not args.student or args.step == "eval", "--student относится к eval.")
    require(not args.remember or args.student, "Сначала укажите eval --student.")
    require(not args.approve or args.step == "recover", "Разрешение действует на один возврат.")
    require(not args.from_u07 or args.step == "pair", "Используйте pair --from-u07.")
    cases = read(HERE / "cases.json")
    if args.step is None:
        offline(cases)
        return
    if args.step == "pair":
        pair = read(WORK / "pair.json" if args.from_u07 else HERE / "pair.json")
        check_pair(pair)
        return
    require(re.fullmatch(r"[a-z0-9-]{1,24}", args.session), "Используйте короткое имя сеанса.")
    sample = "other" if args.other else "api"
    mode = "http" if args.http else "fixture"
    case = cases[sample]
    validate_case(case)
    folder = WORK / f"{args.session}-{mode}-{sample}"
    require(folder.resolve().is_relative_to(WORK.resolve()) and not folder.is_symlink(),
            "Для сеанса нужен обычный каталог внутри .work/u08.")
    task = "u08-" + sample
    edge = Boundary(case, 8080 if args.http else None)
    if args.step == "observe":
        observe(case, folder, edge, task, mode)
        return
    packet = load_incident(folder, task, mode)
    if args.step == "trace":
        for name, reveal in (("blind.txt", False), ("evidence.txt", True)):
            detail = prompt(case, packet, True, reveal)
            output = folder / name
            if not output.exists():
                store(output, detail)
            require(output.read_text(encoding="utf-8") == detail + "\n", "Сведения изменились. Начните новый сеанс.")
        print(f"Откройте в .work/u08/{folder.name} сначала blind.txt, затем evidence.txt.")
    elif args.step == "recover":
        recover(case, packet, folder, edge, args.approve)
    elif args.step == "eval":
        evaluate(case, packet, folder, args.student, args.remember)


def check_pair(pair):
    require(pair["feature_trace_id"] == "B" and pair["spec_rev"] == "B1"
            and pair["scope"] == "local" and type(pair["stop_after"]) is int and pair["stop_after"] == 1,
            "Сверьте редакцию, область и порог остановки.")
    before, after = pair["attempts"]
    require(before["run_id"] and after["run_id"] and before["run_id"] != after["run_id"]
            and before["trace_id"] and after["trace_id"] and before["trace_id"] != after["trace_id"]
            and (before["profile"], after["profile"]) == ("H1", "H0"), "Нужны попытки H1 и H0.")
    require(before["case_rule_sent"] is False and after["case_rule_sent"] is True,
            "Нужна пара с потерей и восстановлением условия о регистре.")
    for row in (before, after):
        require(row["q"] == "API" and row["titles"] == ["API", "api"], "Нужны сравнимые входы API/api.")
        expected = [i for i, t in enumerate(row["titles"], 1) if row["q"] in t]
        require(len(expected) == 1 and row["direct_ids"] == expected
                and all(type(i) is int for i in row["direct_ids"]), "Сверьте прямой контроль B1.")
        if row["case_rule_sent"]:
            require(row["prediction"] == expected, "На H0 не подтверждено восстановление прогноза.")
        print(row["profile"], "условие передано:", row["case_rule_sent"],
              "прогноз:", row["prediction"], "прямой запрос:", row["direct_ids"])
        print("run_id:", row["run_id"], "trace_id:", row["trace_id"])


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, HTTPException, RuntimeError,
            ImportError, SyntaxError, AttributeError) as error:
        print(f"Стоп: {error}", file=sys.stderr)
        sys.exit(2)
