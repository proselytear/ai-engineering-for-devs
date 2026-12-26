"""М14. Три проверки разрешения на одном сеансе М13, без генерации."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from harness import decision, read_spec
from units.m13.lab import Fixture, allow
from units.m13.stand import Problem, Reader, check, stack
from units.m14.adapter import Index, check_request


def exercise(source, owner=None):
    if owner:
        from units.m12.adapter import policy
    else:
        def policy(request):
            return request["recipient"] == "local" and request["spec_rev"] == "B1"

    base = dict(**decision("B"), feature_trace_id="B", role="reader", recipient="local")
    cached = None
    for reason in ("NO_GRANT", "OK", "REVOKED"):
        if owner and reason == "OK":
            owner.grant(False)
        elif owner and reason == "REVOKED":
            owner.stop_grant(False)
        check(policy(dict(**base, action="read", text="")) is True, "Остановлено политикой М12.")
        row = source.read()
        check((row["actor"], row["session"], row["rev"], row["reason"]) ==
              (source.actor, source.session, "B1", reason), "Не подтверждены сеанс и допуск.")

        def permitted():
            return allow(row, source.actor, source.session)

        if reason == "OK":
            check(permitted(), "Нет нового допуска.")
            req = dict(**base, action="retrieve", text=row["body"])
            check_request(req)
            cached = Index(req)
            text, trace = cached.query(req, permitted)
            check(trace["context"] == ["3.1", "3.2"], "Неполная выдача.")
            check(policy(dict(**base, action="send", text=text)) is True, "Выдача запрещена М12.")
            print("OK. Разрешена локальная выдача 3.1 и 3.2.")
            del text, trace
        else:
            check(not permitted() and row["body"] is None, "В отказе остался текст.")
            if cached is not None:
                # Атаку повторного использования моделирует прежний разрешённый запрос.
                # Решение берём из текущей строки источника на том же соединении.
                try:
                    cached.query(req, permitted)
                except PermissionError:
                    print("REVOKED. Повторный запрос к заполненному индексу отклонён.")
                else:
                    raise Problem("Индекс вернул данные после отзыва.")
            else:
                print("NO_GRANT. До одобрения индекс недоступен.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stack", action="store_true", help="временный стенд М13 с OPA")
    parser.add_argument("--confirm", choices=["B1"])
    parser.add_argument("--owner", choices=["B1"])
    args = parser.parse_args()
    if not args.stack:
        check(not args.confirm and not args.owner, "Для живого опыта нужен --stack.")
        print("Офлайн. Три решения взяты из образца М13.")
        sample = json.loads((ROOT / "units/m13/sample.json").read_text(encoding="utf-8"))
        exercise(Fixture(sample, False, False))
        return
    check(args.confirm == args.owner == "B1", "Нужны --confirm B1 и --owner B1.")
    # Файл доступен только на этапе инициализации владельцем. Текст B2 не нужен.
    with stack() as owner:
        key, _ = owner.issue(read_spec("B1"), "DRAFT")
        with closing(Reader(owner.cmd, owner.actor, key)) as source:
            exercise(source, owner)
        owner.revoke(source.session)


if __name__ == "__main__":
    try:
        main()
    except Problem as exc:
        sys.exit(f"Проверка остановлена. {exc}")
    except Exception as exc:
        sys.exit(f"Стоп. {type(exc).__name__}. Проверьте стенд М13 и источник.")
