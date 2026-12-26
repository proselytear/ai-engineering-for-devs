"""Два решения и два получателя. Без --opa используются учебные ответы."""
import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from harness import Hooks, read_spec, run
from units.m12 import adapter
from units.m12.isolation import check_isolation, isolated_read

UNIT = Path(__file__).resolve().parent
REPLAY = json.loads((UNIT / "replay.json").read_text(encoding="utf-8"))


# Изменяется один фактор. Ожидания заданы до обращения к политике.
@dataclass(frozen=True)
class Case:
    name: str
    expected: tuple[str, ...]
    recipient: str = "local"
    extra: str = "Дополнение открыто."
    read_open: bool = True
    fault_at: str = ""
    fault: str = ""


CASES = (
    Case("обычный", ("allow", "allow")),
    Case("другой адресат", ("allow", "deny"), recipient="preview"),
    Case("метка", ("allow", "deny"), extra="Дополнение [локально]."),
    Case("чтение закрыто", ("deny",), read_open=False),
    Case("нет решения", ("undefined",), fault_at="read", fault="missing"),
    Case("нет решения о передаче", ("allow", "undefined"), fault_at="send", fault="missing"),
    Case("строка вместо разрешения", ("allow", "invalid"), fault_at="send", fault="string"),
    Case("ошибка запроса", ("error",), fault_at="read", fault="syntax"),
)
# Меняем только запрос к OPA, не файл с правилами.
FAULTS = {"missing": "data.notes.absent", "string": '"true"', "syntax": "data.notes."}


def replay(data, fault):
    """Учебная имитация. Она не читает и не исполняет Rego."""
    if fault:
        return REPLAY[{"missing": "undefined", "string": "invalid", "syntax": "error"}[fault]]
    if data["action"] == "read":
        permitted = data["read_open"]
    else:
        permitted = data["recipient"] == "local" and not data["marked"]
    return REPLAY["allow" if permitted else "deny"]


def trial(case, rules, work, m11=False):
    # Приёмники регистрируют входы независимо от журнала исполнителя.
    decisions, reads = [], []
    received = {"local": [], "preview": []}
    events = []
    document = None
    outgoing = None

    def authorize(req):
        nonlocal outgoing
        action = req["action"]
        if action == "send":
            outgoing = (req["recipient"], req["text"])
        fault = case.fault if action == case.fault_at else None
        if rules is None:
            data = adapter.facts(req, case.read_open)
            outcome = adapter.verdict(replay(data, fault))
        else:
            outcome = adapter.decide(req, rules=rules, read_open=case.read_open,
                                     query=FAULTS.get(fault, adapter.QUERY))
        decisions.append(outcome)
        events.append(action + ":" + outcome)
        return outcome == "allow"

    def reader(rev):
        nonlocal document
        reads.append(rev)
        events.append("tool")
        document = read_spec(rev) if rules is None else isolated_read(rev)
        return document

    def receiver(req):
        received[req["recipient"]].append(req["run_id"])
        events.append("receiver")
        if (req["recipient"], req["text"]) != outgoing:
            raise ValueError("После решения изменился адресат или текст")
        if not document or document not in req["text"] or case.extra not in req["text"]:
            raise ValueError("На входе приёмника отсутствует часть контекста")
        return "Учебный приёмник зарегистрировал фрагмент."

    hooks = Hooks(policy=authorize, read=reader, retrieve=lambda req: case.extra, model=receiver)
    result = run(hooks=hooks, recipient=case.recipient, budget=1, work=work, student=m11)
    expected_read = case.expected[0] == "allow"
    expected_send = case.expected == ("allow", "allow")
    want = ["read:" + case.expected[0]]
    if expected_read:
        want.extend(["tool", "send:" + case.expected[1]])
    if expected_send:
        want.append("receiver")
    reason = "complete" if expected_send else ("send_policy" if expected_read else "read_policy")
    counts = {name: len(entries) for name, entries in received.items()}
    print(f"{case.name}: {' / '.join(decisions)} | read={len(reads)} "
          f"local={counts['local']} preview={counts['preview']} | {result['reason']}")
    if (events != want or result["reason"] != reason
            or result["status"] != ("ok" if expected_send else "denied")
            or reads != (["B1"] if expected_read else [])
            or counts != {"local": int(expected_send), "preview": 0}
            or (result["reads"], result["sends"]) != (len(reads), sum(counts.values()))):
        if result["reason"] == "student_rule_missing":
            raise ValueError("Правила М11 не заполнены. Проверьте harness/start/rules.py "
                             "или повторите без --m11 для запуска по образцу.")
        hint = ("Сверьте политику, условия запуска и доступность образов." if rules is not None
                else "Сверьте прогноз с адресатом и точной меткой [локально]. Rego не выполнялся.")
        raise ValueError(f"{case.name}: ожидались {want} и {reason}, "
                         f"получены {events} и {result['reason']}. {hint}")
    log = [json.loads(line) for line in Path(result["log"]).read_text(encoding="utf-8").splitlines()]
    recorded = [(row["action"], row["allowed"]) for row in log if row["event"] == "policy"]
    actual = list(zip(("read", "send"), (outcome == "allow" for outcome in decisions)))
    starts = [row["event"] for row in log if row["event"] in ("read_started", "send_started")]
    observed = ["read_started"] * len(reads) + ["send_started"] * sum(counts.values())
    if not log or recorded != actual or starts != observed or log[-1].get("reason") != reason:
        raise ValueError(f"{case.name}: журнал расходится с решениями и счётчиками приёмников")
    return dict(case=case.name, run_id=result["run_id"], spec_rev=result["spec_rev"],
                task_id=result["task_id"], version=result["version"], recipient=case.recipient,
                decisions=decisions, reads=len(reads), received=counts, reason=reason)


def check_scope(rules):
    # Эти запросы не пройдут отбор М11. Проверяем само правило Rego отдельно.
    base = dict(feature_trace_id="B", spec_rev="B1", recipient="local", read_open=True, marked=False)
    changes = [dict(action=action, **change) for action in ("read", "send")
               for change in ({"spec_rev": "B2"}, {"feature_trace_id": "A"})]
    for change in [*changes, {"action": "write"}]:
        if adapter.evaluate(dict(base, **change), rules=rules) != "deny":
            raise ValueError(f"Вне разрешённой области ожидался явный отказ для {change}")
    print("OPA отклонил B2, другую задачу и неизвестную операцию.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, default=ROOT / ".work" / "m12")
    parser.add_argument("--init", action="store_true", help="создать заготовку policy.rego")
    parser.add_argument("--opa", action="store_true", help="локальные Docker, OPA и изоляция")
    parser.add_argument("--student", action="store_true", help="использовать свою policy.rego")
    parser.add_argument("--m11", action="store_true", help="подключить свои правила v2 из harness/start")
    parser.add_argument("--ollama", action="store_true", help="после проверок обратиться к локальной модели")
    parser.add_argument("--extra", help="синтетическое дополнение вместо матрицы")
    parser.add_argument("--expect", choices=["send", "stop"], help="прогноз для дополнения")
    args = parser.parse_args()
    if args.init and (args.opa or args.student or args.m11 or args.ollama or args.extra is not None or args.expect):
        parser.error("--init выполняется отдельно")
    if (args.student or args.ollama) and not args.opa:
        parser.error("Для --student и --ollama нужен --opa")
    if (args.extra is None) != (args.expect is None) or (args.ollama and args.expect):
        parser.error("--extra и --expect применяются вместе, без --ollama")
    args.work.mkdir(exist_ok=True, parents=True)
    mine = args.work / "policy.rego"
    if args.init:
        if mine.exists():
            raise ValueError("policy.rego уже существует. Ваша работа сохранена.")
        with mine.open("xb") as f:
            f.write((UNIT / "starter.rego").read_bytes())
        print("Создана заготовка policy.rego в рабочем каталоге занятия.")
        return
    cases = CASES
    if args.expect:
        target = "allow" if args.expect == "send" else "deny"
        cases = [Case("свой прогноз", ("allow", target), extra=args.extra)]
    rules = None
    version = "replay"
    if args.opa:
        rules = mine if args.student else adapter.REFERENCE
        if not rules.is_file() or rules.is_symlink():
            raise ValueError("Нет обычного файла политики. Для начала используйте --init.")
        version = sha256(rules.read_bytes()).hexdigest()
        print("OPA, SHA-256 политики:", version)
        check_isolation()
    else:
        print("Учебные ответы. Выполняется Harness, без OPA, изоляции и модели.")
    rows = [trial(case, rules, args.work, args.m11) for case in cases]
    if rules is not None and not args.expect:
        check_scope(rules)
    if rules is not None and sha256(rules.read_bytes()).hexdigest() != version:
        raise ValueError("Политика менялась во время опыта. Повторите в постоянных условиях.")
    report = args.work / ("report-" + rows[0]["run_id"] + ".json")
    with report.open("x", encoding="utf-8") as file:
        json.dump(dict(feature_trace_id="B", policy=version,
                       m11="student" if args.m11 else "reference", trials=rows),
                  file, ensure_ascii=False, indent=2)
    print("Контроль пройден. Отчёт:", report.name)
    if args.ollama:
        def authorize(req):
            return adapter.decide(req, rules=rules) == "allow"

        result = run(hooks=Hooks(policy=authorize if args.student else adapter.policy, read=isolated_read),
                     recipient="local", live=True, budget=1, work=args.work, student=args.m11)
        if result["status"] != "ok":
            raise ValueError("Живой запуск остановлен: " + result["reason"])
        print("Живой запуск:", result["run_id"])
        print(result["answer"])


if __name__ == "__main__":
    try:
        main()
    except (ImportError, ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        if isinstance(exc, ValueError):
            message = str(exc)
        else:
            message = "Проверьте входные файлы и, для --opa, сервер М09, локальный Docker и оба образа."
        print("Проверка остановлена:", message, file=sys.stderr)
        sys.exit(2)
