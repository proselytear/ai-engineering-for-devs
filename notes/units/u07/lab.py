"""У07. Локальная проверка ограниченного выпуска на синтетических входах."""
import argparse
from hashlib import sha256
from http.client import HTTPException
import json
import os
from pathlib import Path
import sys
import tempfile
from time import perf_counter_ns
from uuid import uuid4

sys.dont_write_bytecode = True
if sys.version_info < (3, 11):
    sys.exit("Нужен Python 3.11 или новее")
UNIT = Path(__file__).resolve().parent
NOTES = UNIT.parents[1]
sys.path.insert(0, str(NOTES))
from harness import Hooks, decision, read_spec, run
from local_io import direct, generate

RULE = "Если q непустой, в выборку входят заметки, где title содержит q с учётом регистра."
CASES = ("canary", "early", "fixed")
MODELS = ("qwen3.5:4b", "qwen2.5-coder:7b")
STOP_AFTER = 1


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def route_from_u06(path):
    """Переносим параметры сверенного профиля. Старые расходы остаются в прошлом опыте."""
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data["rows"]
    quota, model = rows[0]["quota"], rows[0]["model"]
    require(type(quota) is int and quota in (1, 2) and model in MODELS,
            "Неподдерживаемая квота или модель У06")
    first = rows[:quota + 2]
    require([r["outcome"] for r in first] == ["reply"] * quota + ["quota", "reply"]
            and [r["team"] for r in first] == ["red"] * (quota + 1) + ["blue"]
            and all(r["spec_rev"] == "B1" and r["model"] == model and r["quota"] == quota
                    and r["attempts"] == int(r["outcome"] == "reply") for r in first),
            "В У06 нет контроля квоты red с независимой отправкой blue")
    return dict(model=model, quota=quota, mode=data["mode"], rules=data["rules"],
                run_id=first[0]["run_id"])


def write(folder, name, data):
    with (folder / name).open("x", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.write("\n")


def select(source, profile, room):
    """Лимит в символах относится только к выдержке из B1."""
    if profile == "H0":
        return source, "full"
    rule = next(line for line in source.splitlines() if line.startswith("Если q непустой,"))
    if profile == "H2":
        require(len(rule) <= room, "Недостаточно места для правила")
        return rule, "fixed"
    text = source.splitlines()[0] + "\n" + rule
    return text[:room], "cut" if len(text) > room else "short"


def question(q):
    return (
        "По выдержке из B1 предскажи id в порядке выдачи. Верни JSON с полями "
        "ids (массив целых чисел) и why (краткая причина по-русски). "
        "Если основания недостаточно, верни ids=null и назови пробел.\n"
        f"Заметки (id, title, body): (1, API, ''), (2, api, ''). GET /notes?q={q}"
    )


def prompt(q, fragment):
    return f"{question(q)}\nВыдержка B1:\n{fragment}"


def answer(raw):
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None, ""
    if not isinstance(data, dict):
        return None, ""
    ids, why = data.get("ids"), data.get("why")
    valid = isinstance(ids, list) and all(type(i) is int for i in ids)
    return ids if valid else None, why.strip() if isinstance(why, str) else ""


def student_check():
    from student import intact
    source = read_spec("B1")
    altered = RULE.replace("в выборку входят", "нужно выбрать")
    for doc, fragment, expected in [
        (source, source, True), (source, RULE, True),
        (altered, altered, True), (altered, RULE, False),
        (source, RULE.split(" с учётом")[0], False),
        (source, "с учётом регистра", False),
        (source, RULE + " якобы", False),
        (source + "\n" + RULE, RULE, False), ("", RULE, False)
    ]:
        require(intact(doc, fragment) is expected,
                f"Проверьте intact: ожидалось {expected}, фрагмент {fragment!r}")
    return intact


def attempt(args, folder, event, remaining, guard):
    """В журнале Harness виден вход адаптера. На выходе фиксируем реальную выдержку."""
    q, profile, pool = event["q"], event["assigned"], event["pool"]
    source = ""
    start = perf_counter_ns()

    def read(rev):
        nonlocal source
        source = read_spec(rev)
        return source

    def policy(req):
        if req["recipient"] != "local" or req["spec_rev"] != "B1":
            return False
        if req["action"] == "read":
            return True
        if (req["action"] != "send" or source.splitlines().count(RULE) != 1
                or source not in req["text"] or not req["text"].endswith("\n\n" + question(q))):
            return False
        if remaining[pool] < 1:
            event["blocked"] = "quota"
            return False
        remaining[pool] -= 1
        return True

    def model(req):
        excerpt, kind = select(source, profile, event["room"])
        wire = prompt(q, excerpt)
        # Наблюдаем текст после упаковки. Вход основного Harness всё ещё содержит полную B1.
        fragment = wire.partition("Выдержка B1:\n")[2]
        applied = {"short": "H1", "cut": "H1", "fixed": "H2", "full": "H0"}[kind]
        event.update(call_id=uuid4().hex, profile=applied, fragment=fragment,
                     input_sha256=digest(req["text"]), prompt_sha256=digest(wire),
                     requested_model=args.model if args.live else "sim")
        if args.live:
            raw, metrics = generate(args.model, wire)
        else:
            raw = json.dumps(dict(ids=args.data["predictions"][q], why=args.data["why"]), ensure_ascii=False)
            metrics = args.data["simulated"][kind]
        event.update(metrics)
        event.update(reply_id=uuid4().hex, case_rule_sent=RULE in fragment.splitlines())
        return raw

    def review(result):
        ok = guard(source, event["fragment"])
        require(ok is event["case_rule_sent"], "Проверка фрагмента расходится с B1")
        ids, why = answer(result["answer"])
        event.update(prediction=ids, reason_present=bool(why))
        return ok and ids == event["expected"] and bool(why)

    hooks = Hooks(read=read, policy=policy, model=model, review=review)
    result = run("B", profile=args.profile, hooks=hooks, live=args.live,
                 task_id="u07-" + event["request_id"], work=folder, question=question(q))
    elapsed = round((perf_counter_ns() - start) / 1_000_000, 3)
    for key in ("run_id", "trace_id", "task_id", "feature_trace_id", "spec_rev",
                "status", "reason", "reads", "sends"):
        event[key] = result[key]
    log = Path(result["log"]).read_text(encoding="utf-8").splitlines()
    spans = [json.loads(line) for line in log]
    require(all(s["trace_id"] == result["trace_id"] and s["run_id"] == result["run_id"]
                for s in spans), "Перемешаны события разных запусков")
    event.update(harness_profile=result["profile"], harness_version=result["version"])
    event["spans"] = {s.get("action", s["event"]): s["span_id"] for s in spans}
    require(result["reads"] == 1 and "read_finished" in event["spans"],
            f"Чтение B1 не завершено: {result['reason']}")
    event["source_sha256"] = next(s["sha256"] for s in spans if s["event"] == "read_finished")
    require(event["source_sha256"] == digest(source) == decision("B")["sha256"], "Смена источника")
    event["shown_reply_id"] = None
    if event.get("blocked"):
        require(result["reason"] == "send_policy" and result["sends"] == 0
                and "call_id" not in event, "Отказ квоты не остановил отправку")
        print(f"{pool} q={q}: квота исчерпана, вызовов 0")
        return "quota"

    require(result["status"] == "ok" or result["reason"] == "review",
            f"Harness: {result['reason']}. Проверьте локальный профиль и доступность модели")
    require(result["sends"] == 1 and "reply" in event["spans"], "Неполная трасса")
    require(event["profile"] == profile and any(s["event"] == "send_started"
            and s["sha256"] == event["input_sha256"] for s in spans), "Другой вход адаптера")
    if args.live:
        event["client_ms"] = elapsed
    if pool == "service" and result["status"] == "ok":
        event["shown_reply_id"] = event["reply_id"]
    tokens = event.get("in_tokens"), event.get("out_tokens")
    event["cost"] = (tokens[0] + 4 * tokens[1] if all(
        type(n) is int and n >= 0 for n in tokens) else None)
    if pool == "service":
        event["direct_ids"] = direct(args.data["notes"], q) if args.api else args.data["get"][q]
    print(f"{event['phase']:9} {pool:7} {profile} q={q:3} правило={event['case_rule_sent']} "
          f"прогноз={event['prediction']} GET={event['direct_ids']} "
          f"показ={bool(event['shown_reply_id'])} {event['client_ms']} мс "
          f"токены={tokens} цена={event['cost']}")
    if args.live:
        print("Для разбора:", json.dumps(result["answer"], ensure_ascii=False))
    require(event["direct_ids"] == event["expected"], "Прямая проверка B1 не прошла")
    if not event["case_rule_sent"]:
        return "loss"
    if result["status"] != "ok":
        return "answer"
    return "ok"


def experiment(args, case, folder, events, guard):
    candidate = "H2" if case == "fixed" else "H1"
    remaining = {"service": 7, "shadow": args.quota}
    notes = args.data["notes"]
    require(notes == [dict(id=1, title="API", body=""), dict(id=2, title="api", body="")],
            "Проверьте исходные данные API/api")
    if args.api:
        require(direct(notes) == [1, 2], "В чистом B1 нужны API и api с id 1 и 2")

    def send(phase, profile, q, room, original=None):
        event = dict(phase=phase, request_id=original or uuid4().hex,
                     pool="shadow" if original else "service", assigned=profile, q=q,
                     room=room, expected=[n["id"] for n in notes if q in n["title"]])
        if original:
            event["direct_ids"] = events[-1]["direct_ids"]
        events.append(event)
        outcome = attempt(args, folder, event, remaining, guard)
        event["outcome"] = outcome
        return outcome

    # Для исправленной версии повторяем обнаруженный риск до ограниченного выпуска.
    for q, room in [("PI", 110), ("API", 110 if case == "canary" else 85)]:
        require(send("base", "H0", q, room) == "ok", "H0 не прошла контроль, выпуск закрыт")
        copy = send("shadow", candidate, q, room, events[-1]["request_id"])
        if copy == "quota":
            return "HOLD"
        if copy == "loss":
            return "STOP_SHADOW"
        require(copy == "ok", "Проверьте ответ в тени. Допуска нет")

    if args.live:
        require(input("Оба объяснения в каждой паре верны по B1? Для допуска введите да: ")
                .strip().lower() == "да", "Допуск не подтверждён")
    # Только третье обращение в группе идёт кандидату. Исходная версия остаётся доступной.
    route = candidate
    losses = 0
    for q in ("AP", "ap", "API"):
        outcome = send("canary", route if q == "API" else "H0", q, 85)
        losses += int(outcome == "loss")
        if losses >= STOP_AFTER and events[-1]["profile"] == candidate:
            print("STOP: потеря условия. Новые запросы идут на H0.")
            route = "H0"
            break
        require(outcome == "ok", "Ошибка ответа. Расширение заблокировано")
    if route == candidate:
        if args.live:
            require(input("Объяснения в ограниченной группе верны? да/нет: ").strip().lower() == "да",
                    "Нужна проверка качества, допуск остановлен")
        return "LIMITED"
    for q in ("API", "api"):
        require(send("recovery", route, q, 85) == "ok", "Восстановление не подтверждено")
    if args.live:
        require(input("Оба объяснения после возврата верны? да/нет: ").strip().lower() == "да",
                "Качество после возврата не подтверждено")
    return "ROLLBACK"


def verify(case, rows, status, quota):
    expected = {"early": "STOP_SHADOW", "canary": "ROLLBACK", "fixed": "LIMITED"}
    target = expected[case] if quota >= 2 else "HOLD"
    require(status == target, f"Получено {status}, ожидалось {target}")
    for key in ("run_id", "trace_id", "call_id", "reply_id"):
        ids = [r[key] for r in rows if key in r]
        require(len(ids) == len(set(ids)), f"Повторный {key}")
    phases = [r["phase"] for r in rows]
    plan = ["base", "shadow"] * min(2, quota + 1)
    if status in ("ROLLBACK", "LIMITED"):
        plan += ["canary"] * 3
        require([r["profile"] for r in rows[4:7]] ==
                ["H0", "H0", "H1" if case == "canary" else "H2"], "Ошибка доли выпуска")
    if status == "ROLLBACK":
        plan += ["recovery"] * 2
        require(all(r["profile"] == "H0" and r["case_rule_sent"] and r["shown_reply_id"]
                    for r in rows[-2:]), "Нет подтверждения возврата на H0")
    require(phases == plan, "Проверьте порядок запуска и остановки")
    primary = [r["request_id"] for r in rows if r["pool"] == "service"]
    require(len(primary) == len(set(primary)), "Повторно учтён клиентский вопрос")
    inputs = {}
    for idx, row in enumerate(rows):
        if row["pool"] == "shadow":
            prev = rows[idx - 1]
            require(all(prev[key] == row[key] for key in ("request_id", "q", "room"))
                    and row["shown_reply_id"] is None, "Ошибка изоляции копии")
        elif row["outcome"] == "ok":
            require(row["shown_reply_id"] == row["reply_id"], "Потеряна связь с показом")
        if row["outcome"] == "loss":
            require(row["status"] == "denied" and row["shown_reply_id"] is None,
                    "Потеря основания не остановила показ")
        if row["sends"]:
            previous = inputs.setdefault(row["q"], row["input_sha256"])
            require(previous == row["input_sha256"], "Для одного q меняется вход до отбора")
            require(row["prompt_sha256"] == digest(prompt(row["q"], row["fragment"])),
                    "Невозможно восстановить запрос")
    require(len(set(inputs.values())) == len(inputs), "Разные q получили одинаковый вход")
    for pool in ("service", "shadow"):
        calls = [r for r in rows if r["pool"] == pool and r["sends"]]
        costs = [r["cost"] for r in calls]
        total = sum(costs) if None not in costs else "неизвестно"
        print(f"{pool}: вызовов {len(calls)}, расчётная стоимость {total}")
    print(f"{case}: {status}")


def pair(rows, settings):
    fields = ("run_id", "trace_id", "profile", "q", "case_rule_sent", "prediction", "direct_ids")
    attempts = [dict(titles=["API", "api"], **{k: row[k] for k in fields})
                for row in rows if row["phase"] in ("canary", "recovery") and row["q"] == "API"]
    return dict(feature_trace_id="B", spec_rev="B1", scope="local",
                model=settings["model"], get=settings["get"],
                stop_after=STOP_AFTER, attempts=attempts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES)
    parser.add_argument("--profile", choices=("auto", "manual"), default="auto")
    parser.add_argument("--from-u06", type=Path, help="запись маршрута У06")
    parser.add_argument("--quota", type=int, choices=range(3),
                        help="лимит теневых вызовов на один опыт")
    parser.add_argument("--student", action="store_true", help="проверка из student.py")
    parser.add_argument("--save", action="store_true", help="сохранить новый каталог опыта")
    parser.add_argument("--api", action="store_true", help="читать локальные учебные notes:8080")
    parser.add_argument("--live", action="store_true", help="вызвать Ollama:11434")
    parser.add_argument("--model", choices=MODELS)
    args = parser.parse_args()
    if not args.case and (args.api or args.live or args.save or args.quota is not None or args.from_u06):
        parser.error("Для этого режима укажите один --case")
    if args.model and not args.live:
        parser.error("--model применим только c --live")
    args.data = json.loads((UNIT / "samples.json").read_text(encoding="utf-8"))
    prior = route_from_u06(args.from_u06) if args.from_u06 else None
    available = prior["quota"] if prior else 2
    if args.quota is None:
        args.quota = available
    require(args.quota <= available, "Запросите новую квоту в У06 или сократите опыт")
    if prior:
        require(args.model in (None, prior["model"]), "Для смены маршрута нужна новая проверка")
        args.model = prior["model"]
    args.model = args.model or MODELS[0]
    guard = student_check() if args.student else lambda source, fragment: RULE in fragment.splitlines()
    root = Path(os.environ.get("U07_WORK", NOTES / ".work/u07"))
    root.mkdir(exist_ok=True, parents=True)
    for case in [args.case] if args.case else CASES:
        settings = dict(case=case, quota=args.quota, stop_after=STOP_AFTER, route=prior,
                        model=args.model if args.live else "sim",
                        get="localhost" if args.api else "sample", student=args.student)
        print(settings)
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            folder = Path(tempfile.mkdtemp(prefix=case + "-", dir=root)) if args.save else Path(tmp)
            rows = []
            status = "INCOMPLETE"
            try:
                outcome = experiment(args, case, folder, rows, guard)
                verify(case, rows, outcome, args.quota)
                status = outcome
                if args.save and status == "ROLLBACK":
                    write(folder, "pair.json", pair(rows, settings))
            finally:
                if args.save:
                    write(folder, "trace.json", dict(**settings, status=status, attempts=rows))
                    print("Каталог опыта:", folder)
            if status == "HOLD":
                raise ValueError("Недостаточно копий. Допуска нет, H0 доступна")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError,
            ImportError, SyntaxError, HTTPException, RuntimeError,
            StopIteration, EOFError) as error:
        print(f"Стоп: {error}", file=sys.stderr)
        sys.exit(2)
