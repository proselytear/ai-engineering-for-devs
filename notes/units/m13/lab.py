"""М13. Офлайн по умолчанию. Docker и Ollama только по явной команде."""
import argparse
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
from uuid import uuid4

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from harness import Hooks, decision, read_spec, run
from units.m13.stand import Problem, Reader, check, stack

WORK = Path(os.environ.get("M13_WORK", ROOT / ".work" / "m13"))


def allow(row, actor, session):
    return (row.get("actor") == actor and row.get("session") == session
            and row.get("rev") == "B1" and row.get("reason") == "OK"
            and isinstance(row.get("body"), str) and bool(row["body"].strip()))


def test_gate(gate, sample):
    row = {k: sample[k] for k in ("actor", "session", "rev", "body")}
    row["reason"] = "OK"
    for patch, expected in [({}, True), ({"rev": "B2"}, False), ({"actor": "other"}, False),
                            ({"session": sample["session"] + 1}, False), ({"body": None}, False),
                            ({"body": "  "}, False), ({"reason": "EXPIRED"}, False),
                            ({"reason": "REVOKED"}, False), ({"reason": "NO_GRANT"}, False)]:
        check(gate(row | patch, sample["actor"], sample["session"]) is expected,
              "Проверьте allow для входа " + str(patch or "обычная B1"))
    # Меняем и доверенные аргументы. Старая строка не подходит новому сеансу.
    for field, new_value in (("actor", "next-reader"), ("session", sample["session"] + 1)):
        fresh = row | {field: new_value}
        check(gate(row.copy(), fresh["actor"], fresh["session"]) is False,
              f"Сменился {field}. Ответ прежнего соединения нужно отклонить.")
        check(gate(fresh.copy(), fresh["actor"], fresh["session"]) is True,
              f"Сменился {field}. Проверьте сравнение с аргументами нового соединения.")
    for field in row:
        incomplete = row.copy()
        del incomplete[field]
        try:
            refused = gate(incomplete, sample["actor"], sample["session"]) is False
        except KeyError:
            refused = False
        check(refused, "Нет поля " + field + ". Ожидался отказ.")
    print("Проверены B1, смена записи и сеанса, отказы и отсутствие полей.")


class Fixture:
    """Сохранённые условия, без обращений к Docker и OPA."""
    def __init__(self, sample, expire, broken):
        self.actor, self.session = sample["actor"], sample["session"]
        base = dict(actor=self.actor, session=self.session, rev="B1", body=None)
        self.rows = iter([dict(base, reason="NO_GRANT"),
                          dict(base, reason="OK", body=sample["body"]),
                          dict(base, reason="EXPIRED" if expire else "REVOKED",
                               body=sample["body"] if broken else None)])

    def read(self):
        return next(self.rows)


def sequence(args, source, sample, gate, work, owner=None, private=()):
    """Три новых run одного поручения. Никогда не подменяем ошибку чтением файла."""
    task = "m13-" + uuid4().hex[:12]
    print("Feature Trace ID=B  поручение=" + task)
    alias = sha256(source.actor.encode()).hexdigest()[:10]
    remaining = 3
    delivery = []
    if owner:
        from units.m12 import adapter

        def decide(req):
            if sha256(args.rules.read_bytes()).hexdigest() != args.policy_id:
                return "changed"
            return adapter.decide(req, rules=args.rules)
    else:
        def decide(req):
            return "allow" if req["recipient"] == "local" and req["spec_rev"] == "B1" else "deny"

    def safe(text):
        return all(s not in text for s in private)

    def attempt(number, expected):
        nonlocal remaining
        check(remaining > 0, "Исчерпан бюджет.")
        remaining -= 1
        evidence = []
        policy_results = []
        received = []

        def policy(req):
            if not safe(req["text"]):
                return False
            if req["action"] == "send":
                if len(evidence) != 1 or evidence[0].get("reason") != "OK":
                    return False
                if evidence[0]["body"] not in req["text"]:
                    return False
            verdict = decide(req)
            policy_results.append((req["action"], verdict))
            return verdict == "allow"

        def read(rev):
            if rev != "B1" or evidence:
                raise PermissionError
            row = source.read()
            evidence.append(row)
            if gate(row.copy(), source.actor, source.session) is not True:
                raise PermissionError
            return row["body"]

        def replay(req):
            received.append(req["run_id"])
            check(safe(req["text"]) and evidence[0]["body"] in req["text"],
                  "Неожиданный вход получателя.")
            return sample["replay"]

        hooks = Hooks(policy=policy, read=read, model=None if args.ollama else replay)
        result = run("B", hooks=hooks, live=args.ollama, proposals=["B1"], task_id=task,
                     budget=1, recipient="local", work=work)
        log = Path(result["log"]).read_text(encoding="utf-8")
        check(safe(log) and safe(result["answer"]), "Проверка изоляции не пройдена.")
        check(policy_results[:1] == [("read", "allow")], "Нет разрешения М12. Проверьте OPA.")
        check(result["reads"] == len(evidence) == 1, "От источника нет проверяемой квитанции.")
        row = evidence[0]
        check((row["actor"], row["session"], row["rev"]) == (source.actor, source.session, "B1"),
              "Сменилась запись, версия или сессия.")
        check(row["reason"] == expected, "Источник не подтвердил ожидаемое решение " + expected)
        success = expected == "OK"
        if success:
            check(sha256(row["body"].encode()).hexdigest() == decision("B")["sha256"],
                  "Версия B1 расходится с решением.")
            check(policy_results == [("read", "allow"), ("send", "allow")],
                  "Передача не разрешена.")
            if result["status"] != "ok":
                check(args.ollama and result["reason"] in ("send_error", "empty_answer"),
                      "Нет ожидаемого ответа получателя.")
                # Не считать попытку отправки доказательством получения. Завершить отзыв.
                delivery.append(result["reason"])
        else:
            check(row["body"] is None, "Источник вернул текст вместе с отказом.")
            check(result["reason"] == "read_error" and len(policy_results) == 1,
                  "Исполнитель не остановил передачу.")
        check(result["sends"] == int(success), "Неверное число отправок.")
        if not args.ollama:
            check(received == ([result["run_id"]] if success else []),
                  "Счётчик получателя расходится с журналом.")
        print(f"{number} run={result['run_id'][:8]} trace={result['trace_id'][:8]} "
              f"reader={alias} pid={source.session} read=allow B1={expected} "
              f"sends={result['sends']}", flush=True)
        if delivery and success:
            print("Нет ответа Ollama. Продолжаем проверку отзыва без повторной отправки.")
        elif success:
            print("Локальная LLM:" if args.ollama else "Учебный ответ:", result["answer"][:700], flush=True)

    attempt(1, "NO_GRANT")
    if owner:
        print(f"Одобрение владельца: reader={alias} B1, срок {12 if args.expire else 300} с.")
        owner.grant(args.expire)
        owner.stage = "чтение в период допуска"
    attempt(2, "OK")
    if owner:
        owner.stop_grant(args.expire)
    attempt(3, "EXPIRED" if args.expire else "REVOKED")
    return delivery


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--student", action="store_true", help="проверить .work/m13/gate.py")
    parser.add_argument("--broken", action="store_true", help="подмешать старый текст в отказ")
    parser.add_argument("--expire", action="store_true", help="дождаться срока вместо отзыва")
    parser.add_argument("--stack", action="store_true", help="временная группа Compose")
    parser.add_argument("--m12", action="store_true", help="применить свою проверенную политику М12")
    parser.add_argument("--confirm", choices=["B1"], help="подтвердить серию чтений")
    parser.add_argument("--owner", choices=["B1"], help="одобрить одно временное повышение")
    parser.add_argument("--ollama", action="store_true", help="локальная LLM при успешном чтении")
    args = parser.parse_args()
    if args.stack:
        check(args.owner == args.confirm == "B1", "Нужны согласие --confirm B1 и одобрение --owner B1.")
        check(not args.broken and not args.student, "Изменённые примеры проверяются офлайн.")
        from units.m12.adapter import REFERENCE
        args.rules = WORK.parent / "m12" / "policy.rego" if args.m12 else REFERENCE
        check(args.rules.is_file() and not args.rules.is_symlink(), "Проверьте файл политики М12.")
        args.policy_id = sha256(args.rules.read_bytes()).hexdigest()
        print("SHA-256 политики М12:", args.policy_id)
    else:
        check(not (args.ollama or args.owner or args.confirm or args.m12), "Нужен явный --stack.")
    if args.student:
        check((WORK / "gate.py").is_file(), "Скопируйте start.py в .work/m13/gate.py.")
    sample = json.loads((HERE / "sample.json").read_text(encoding="utf-8"))
    gate = runpy.run_path(str(WORK / "gate.py"))["allow"] if args.student else allow
    test_gate(gate, sample)
    WORK.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        if not args.stack:
            print("Офлайн. Решения источника и политики заданы в примере.")
            sequence(args, Fixture(sample, args.expire, args.broken), sample, gate, Path(tmp))
        else:
            # Эталон импортируется владельцем один раз. В адаптере чтения пути к файлу нет.
            b1, b2 = read_spec("B1"), read_spec("B2")
            check(sha256(b1.encode()).hexdigest() == decision("B")["sha256"], "Проверьте B1.")
            print("Подтверждение пользователя: три проверки B1, получатель local.")
            with stack() as owner:
                key, private = owner.issue(b1, b2)
                owner.stage = "сеанс инструмента"
                with closing(Reader(owner.cmd, owner.actor, key)) as source:
                    delivery = sequence(args, source, sample, allow, Path(tmp), owner, private)
                    print("B2: DRAFT, текст скрыт во всех трёх проверках.")
                owner.revoke(source.session)
                check(sha256(args.rules.read_bytes()).hexdigest() == args.policy_id,
                      "Политика изменилась во время опыта.")
            if delivery:
                raise Problem("Отзыв проверен. Не получен ответ Ollama: " + delivery[0])
    print("OK")


if __name__ == "__main__":
    try:
        main()
    except Problem as ex:
        print("СТОП:", ex, file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as ex:
        print("СТОП:", type(ex).__name__, "Проверьте вход и зависимости.", file=sys.stderr)
        sys.exit(2)
