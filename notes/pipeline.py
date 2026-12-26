"""Подключение компонентов М09, М12, М14 и М15 к одному запуску М11."""
import argparse
from contextlib import redirect_stdout
from dataclasses import dataclass, fields, replace
import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory

from harness import Hooks, read_spec, run

ROOT = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Profile:
    mcp: bool = False
    opa: bool = False
    retrieve: bool = False
    memory: bool = False
    student: bool = False
    student_opa: bool = False
    student_retrieve: bool = False
    live_bank: bool = False
    student_memory: bool = False


def memory_hook(profile, revoke):
    from units.m15 import adapter as bank

    if profile.memory and not (profile.student_memory or revoke == "memory"):
        return bank.memory
    rule = bank.permit
    if profile.student_memory:
        from units.m15.lab import check_rule
        source = ROOT / ".work/m15/access.py"
        if not source.is_file() or source.resolve() != source:
            raise ValueError("Нужен свой файл .work/m15/access.py из М15")
        rule = runpy.run_path(str(source)).get("permit")
        if not callable(rule):
            raise ValueError("Заполните permit в М15")
        check_rule(rule)

    def lookup(_):
        with redirect_stdout(sys.stderr):
            report = bank.experiment(live_bank=profile.live_bank)
        return bank.validated_hint(report)

    return bank.hook(bank.Access(active=revoke != "memory"), lookup, rule)


def connect(profile, feature="B", revoke=None):
    """Собираем профиль заново. Разрешения и источники B действуют только для B."""
    use_memory = profile.memory or profile.live_bank or profile.student_memory
    if feature != "B" and any((profile.mcp, profile.opa, profile.student_opa,
                               profile.retrieve, profile.student_retrieve, use_memory)):
        raise ValueError("Компоненты М09, М12, М14 и М15 настроены на B. Выберите чистый профиль.")
    read, retrieve, memory = read_spec, None, None
    if profile.mcp:
        from units.m09.adapter import read
    if profile.student_retrieve:
        from units.m14.adapter import TOPICS, parts, search
        from units.m14.student import choose

        def retrieve(req):
            text, trace = search(req, selector=choose)
            topics = {row.topic for row in parts(req) if row.key in trace["context"]}
            if topics != set(TOPICS["pair"].needs):
                raise ValueError("Для этого вопроса нужны оба условия B1")
            return text
    elif profile.retrieve:
        from units.m14.adapter import retrieve
    if revoke == "memory" and not use_memory:
        raise ValueError("Для отзыва памяти укажите --memory или --live-bank")
    if use_memory:
        memory = memory_hook(profile, revoke)

    base = Hooks().policy
    if profile.opa or profile.student_opa:
        from units.m12 import adapter as opa
        if profile.student_opa or revoke == "read":
            rules = ROOT / ".work/m12/policy.rego" if profile.student_opa else opa.REFERENCE
            if not rules.is_file() or rules.resolve() != rules:
                raise ValueError("Нужен обычный файл политики. Проверьте настройку М12.")

            def base(req):
                return opa.decide(req, rules=rules, read_open=revoke != "read") == "allow"
        else:
            base = opa.policy

    def policy(req):
        # Решение внешней политики само по себе не отменяет локальный отзыв.
        return base(req) is True and req["action"] != revoke

    return Hooks(read=read, policy=policy, retrieve=retrieve, memory=memory)


def execute(profile, feature="B", *, live=False, rev=None, revoke=None, work=None):
    hooks = connect(profile, feature, revoke)
    result = run(feature, hooks=hooks, student=profile.student, live=live, work=work,
                 proposals=None if rev is None else [rev])
    result["components"] = [name for name, enabled in vars(profile).items() if enabled]
    return result


def check(profile):
    """Проверка выбранных адаптеров. Модель не вызывается, записи временные."""
    if profile.live_bank:
        raise ValueError("Живой банк доступен только в run")
    failures = 0

    def expect(name, result, reason, reads, sends):
        nonlocal failures
        observed = result["reason"], result["reads"], result["sends"]
        ok = observed == (reason, reads, sends)
        failures += not ok
        print("OK" if ok else "FAIL", name, *observed)
        if not ok:
            print("  ожидалось", reason, reads, sends)

    with TemporaryDirectory() as work:
        result = execute(profile, work=work)
        expect("B1", result, "complete", 1, 1)
        if failures:
            return 1
        for action in ("read", "send"):
            result = execute(profile, revoke=action, work=work)
            expect("отзыв " + action, result, action + "_policy", int(action == "send"), 0)
        if profile.memory or profile.student_memory:
            result = execute(profile, revoke="memory", work=work)
            expect("отзыв памяти", result, "complete", 1, 1)
            rows = map(json.loads, Path(result["log"]).read_text(encoding="utf-8").splitlines())
            if [r["size"] for r in rows if r["event"] == "memory"] != [0]:
                print("FAIL После отзыва в запрос попало содержимое памяти")
                failures += 1
        expect("проект B2", execute(profile, rev="B2", work=work), "wrong_revision", 0, 0)
        hooks = connect(profile)
        changed = replace(hooks, read=lambda rev: hooks.read(rev) + "!")
        expect("подмена", run(hooks=changed, student=profile.student, work=work),
               "content_mismatch", 1, 0)
        if profile.opa or profile.student_opa:
            marked = replace(hooks, memory=lambda req: "[локально] тестовая строка")
            expect("метка М12", run(hooks=marked, student=profile.student, work=work),
                   "send_policy", 1, 0)

        # Для нового поручения оставляем только алгоритм. Сверяем весь запрос C.
        clean = connect(Profile(student=profile.student), "C")
        captured = []
        probe = replace(clean, model=lambda req: captured.append(req["text"]) or "probe")
        result = run("C", hooks=probe, student=profile.student, work=work)
        expect("C1", result, "complete", 1, 1)
        root = ROOT / "harness"
        skill = (root / "review.md").read_text(encoding="utf-8")
        case = json.loads((root / "cases.json").read_text(encoding="utf-8"))["C"]
        expected = "\n\n".join([skill, "Источник harness/specs/C1.md\n" + read_spec("C1"),
                                 case["question"]])
        if captured != [expected]:
            failures += 1
            print("FAIL Вход C отличается от поручения с единственным источником C1")
    return int(failures > 0)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    launch = commands.add_parser("run", help="Один запуск")
    launch.add_argument("--feature", choices=["A", "B", "C"], default="B")
    launch.add_argument("--rev", help="Проверить предложение редакции")
    launch.add_argument("--live", action="store_true", help="Локальная Ollama вместо записи")
    launch.add_argument("--revoke", choices=["read", "send", "memory"], help="Отозвать право")
    verify = commands.add_parser("check", help="Самопроверка без генерации")
    for cmd in (launch, verify):
        cmd.add_argument("--mcp", action="store_true", help="Чтение через сервер М09")
        opa = cmd.add_mutually_exclusive_group()
        opa.add_argument("--opa", action="store_true", help="Политика М12 через OPA")
        opa.add_argument("--student-opa", action="store_true", help="Своя политика в .work/m12/policy.rego")
        search = cmd.add_mutually_exclusive_group()
        search.add_argument("--retrieve", action="store_true", help="Поиск М14")
        search.add_argument("--student-retrieve", action="store_true", help="Свой отбор М14")
        bank = cmd.add_mutually_exclusive_group()
        bank.add_argument("--memory", action="store_true", help="Воспроизведение М15")
        if cmd is launch:
            bank.add_argument("--live-bank", action="store_true", help="Временный Hindsight М15")
        cmd.add_argument("--student-memory", action="store_true", help="Свой доступ из М15")
        cmd.add_argument("--student", action="store_true", help="Свои правила М11")
    args = parser.parse_args(argv)
    profile = Profile(**{f.name: getattr(args, f.name, False) for f in fields(Profile)})
    try:
        if args.action == "check":
            return check(profile)
        result = execute(profile, args.feature, live=args.live, rev=args.rev, revoke=args.revoke)
    except (ValueError, ImportError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return {"ok": 0, "denied": 2, "error": 1}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
