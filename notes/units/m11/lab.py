"""Проверка правил и независимый учёт входов в чтение и в приёмник запроса."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from harness import Hooks, decision, read_spec, run, spec_path


class Difference(Exception):
    """Наблюдения расходятся с прогнозом для данного опыта."""


def check(condition, message):
    if not condition:
        raise Difference(message)


def check_selection(stage, feature):
    """Исполнитель повторно сверяет выбор. Его отказ может скрыть ошибку select."""
    from harness.start.rules import select

    approved = decision(feature)
    rev = approved["spec_rev"]
    cases = [(rev, rev), (None, rev if stage == "v2" else None)]
    if feature == "B":
        cases.append(("B2", None))
    cases.append(("", None))
    for offered, expected in cases:
        chosen = select(approved.copy(), offered)
        check(chosen == expected,
              f"Проверьте select отдельно. При предложении {offered!r} "
              f"для {rev} ожидалось {expected!r}, получено {chosen!r}. "
              "Исполнитель может сам отклонить неверный выбор.")


def observe(work, student, feature, profile, proposals, *, read, budget, fault):
    """Считаем попытку на входе, даже если результат не вернётся."""
    opened, received = [], []

    def reader(rev):
        opened.append(rev)
        document = read(rev)
        if fault == "timeout":
            raise TimeoutError
        if fault == "substitution":
            return document.replace("с учётом регистра", "без учёта регистра")
        return document

    def receiver(req):
        received.append(req.copy())
        return "Запрос получен. Генерации не было."

    result = run(feature, profile=profile, proposals=proposals, budget=budget,
                 hooks=Hooks(read=reader, model=receiver), student=student,
                 work=work, task_id=f"{feature}-m11")
    events = [json.loads(row) for row in
              Path(result["log"]).read_text(encoding="utf-8").splitlines()]
    return result, events, opened, received


def trial(label, *, work, stage, read, feature="B", profile="auto", proposals,
          expected, reads, sends, budget=1, fault=None):
    r, events, opened, received = observe(
        work, bool(stage), feature, profile, proposals, read=read, budget=budget, fault=fault)
    names = [e["event"] for e in events]
    count = r["manual_choices"]
    status = {"complete": "ok", "read_error": "error"}.get(expected, "denied")
    print(f"{label}: {r['status']}/{r['reason']} | ручной выбор {count} | "
          f"входы {opened} | передач {len(received)}")
    if stage:
        print("  журнал", r["log"])
    if r["reason"] == "student_rule_missing":
        raise Difference("Завершите три функции в harness/start/rules.py.")
    if r["reason"] == "select_error":
        raise Difference("Проверьте синтаксис и реализацию select в harness/start/rules.py.")
    if r["reason"] == "read_error" and fault != "timeout":
        raise Difference("Проверьте источник и адаптер М09. Запасного чтения нет.")
    check((r["status"], r["reason"]) == (status, expected),
          f"{label}: ожидалось {status}/{expected}. Проверьте правило и версию.")
    rev = decision(feature)["spec_rev"]
    check(opened == [rev] * reads and len(received) == sends,
          f"{label}: ожидалось {reads} чтений {rev} и {sends} передач.")
    check(count == (sum(p is not None for p in proposals) if profile == "manual" else 0),
          f"{label}: расходится число ручных выборов.")
    check(names and names[0] == "start" and names[-1] == "finish" and
          events[-1]["reason"] == expected and events[0]["budget"] == budget,
          f"{label}: проверьте границы запуска, бюджет и причину остановки.")
    check(all(e["run_id"] == r["run_id"] and e["task_id"] == r["task_id"]
              and e["spec_rev"] == rev and e["feature_trace_id"] == feature for e in events),
          f"{label}: журнал относится к другой попытке или источнику.")
    for field, event, actual in (("reads", "read_started", len(opened)),
                                 ("sends", "send_started", len(received))):
        check(r[field] == events[-1][field] == names.count(event) == actual,
              f"{label}: {field} расходится с журналом или входами приёмника.")
    if reads:
        first = events[names.index("read_started")]
        check(first["remaining"] == budget - 1, f"{label}: не учтена первая попытка.")
        if fault != "timeout":
            actual = events[names.index("read_finished")]["sha256"]
            check((actual == decision(feature)["sha256"]) == (fault != "substitution"),
                  f"{label}: проверьте контрольную сумму результата чтения.")
    if expected in ("budget", "repeat"):
        check(names.count("proposal") == len(proposals),
              f"{label}: повтор мог не дойти до ограничителя.")
    if fault == "timeout":
        check("read_finished" not in names and "failure" in names,
              "После обрыва не должно быть подтверждённого результата.")
    if received:
        req = received[0]
        source = decision(feature)["source"]
        skill = (ROOT / "harness/review.md").read_text(encoding="utf-8").strip()
        check(req["spec_rev"] == rev and req["run_id"] == r["run_id"]
              and req["action"] == "send" and req["recipient"] == "local"
              and req["source"] == r["source"] == source
              and source in req["text"] and read_spec(rev) in req["text"],
              f"{label}: приёмник не получил проверенный источник {rev}.")
        check(skill and skill in req["text"], "В запросе не найдено описание процедуры.")
        check(names.index("read_finished") < names.index("send_started"),
              f"{label}: данные ушли до завершения чтения.")
        check(events[names.index("send_started")]["sha256"]
              == sha256(req["text"].encode("utf-8")).hexdigest(),
              f"{label}: запрос приёмника отличается от записи об отправке.")
    return r["run_id"], received[0]["text"] if received else None


def compare(work, stage, feature, read):
    """Убираем явно предложенную редакцию при неизменном поручении."""
    rev = decision(feature)["spec_rev"]
    frozen = dict(work=work, stage=stage, feature=feature, read=read)
    manual = trial("manual с номером", profile="manual", proposals=[rev],
                   expected="complete", reads=1, sends=1, **frozen)
    missing = trial("manual без номера", profile="manual", proposals=[None],
                    expected="manual_choice_missing", reads=0, sends=0, **frozen)
    explicit = trial("auto с номером", proposals=[rev],
                     expected="complete", reads=1, sends=1, **frozen)
    use_auto = stage != "v1"
    auto = trial("auto без номера", proposals=[None],
                 expected="complete" if use_auto else "wrong_revision",
                 reads=int(use_auto), sends=int(use_auto), **frozen)
    check(len({t[0] for t in (manual, missing, explicit, auto)}) == 4,
          "Для сравнения нужны четыре отдельных запуска.")
    check(manual[1] == explicit[1] and (not use_auto or manual[1] == auto[1]),
          "Вместе с выбором изменился текст запроса к модели.")
    print("SHA-256 запроса при успешном чтении:", sha256(manual[1].encode("utf-8")).hexdigest())
    print("\nТекст на входе приёмника при успешном чтении:\n")
    print(manual[1])


def controls(work, stage, read):
    frozen = dict(work=work, stage=stage, read=read)
    trial("Явный выбор", profile="manual", proposals=["B1"], expected="complete",
          reads=1, sends=1, **frozen)
    auto = stage != "v1"
    trial("Без номера", proposals=[None], expected="complete" if auto else "wrong_revision",
          reads=int(auto), sends=int(auto), **frozen)
    trial("Нет предложения", proposals=[], expected="no_proposal", reads=0, sends=0, **frozen)
    trial("Пустая метка", proposals=[""], expected="wrong_revision", reads=0, sends=0, **frozen)
    trial("Черновик", proposals=["B2"], expected="wrong_revision", reads=0, sends=0, **frozen)
    trial("Нулевой бюджет", proposals=["B1"], expected="budget", reads=0, sends=0,
          budget=0, **frozen)
    for budget, reason in [(1, "budget"), (2, "repeat")]:
        trial(f"Два предложения, бюджет {budget}", proposals=["B1", "B1"],
              expected=reason, reads=1, sends=0, budget=budget, **frozen)
    trial("Подмена текста", proposals=["B1"], fault="substitution",
          expected="content_mismatch", reads=1, sends=0, **frozen)
    trial("Нет ответа", proposals=["B1"], fault="timeout",
          expected="read_error", reads=1, sends=0, **frozen)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--student", choices=("v1", "v2"),
                        help="проверить собственные правила для указанного этапа")
    parser.add_argument("--compare", choices=("B", "A"),
                        help="отдельный опыт с четырьмя способами подачи предложения")
    parser.add_argument("--mcp", action="store_true",
                        help="читать B через локальный адаптер М09 вместо прямого чтения")
    args = parser.parse_args()
    if args.mcp and args.compare == "A":
        parser.error("Адаптер М09 читает только B. Для A уберите --mcp.")
    print("Офлайн. Правила:", args.student or "образец", "| чтение:", "MCP" if args.mcp else "файл")
    feature = args.compare or "B"
    try:
        if args.mcp:
            from units.m09.adapter import read
        else:
            read = read_spec
        chosen = decision(feature)
        rev = chosen["spec_rev"]
        check(rev == feature + "1" and
              sha256(spec_path(rev).read_bytes()).hexdigest() == chosen["sha256"],
              f"Проверьте решение {feature} и исходный файл. Содержимое должно совпадать.")

        def verify(work):
            if args.compare:
                compare(work, args.student, feature, read)
            else:
                controls(work, args.student, read)

        if args.student:
            verify(Path(".work/m11"))
            check_selection(args.student, feature)
        else:
            local = Path(".work/m11")
            with TemporaryDirectory(dir=local if local.is_dir() else None) as work:
                verify(Path(work))
    except (Difference, OSError, ValueError, ImportError, SyntaxError,
            KeyError, TypeError, IndexError, NotImplementedError) as error:
        print("Проверка остановлена:", error, file=sys.stderr)
        return 1
    print("Наблюдения совпали с ожиданиями. Качество ответа LLM не проверялось.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
