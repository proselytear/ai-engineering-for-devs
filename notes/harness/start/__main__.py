"""Check the learner's rules without a model or a network connection."""
from tempfile import TemporaryDirectory

from .. import run
from .. import Hooks
from . import rules


def main():
    exercises = [
        ("select", [({"spec_rev": "A1"}, "A1", "A1"),
                    ({"spec_rev": "B1"}, None, "B1"),
                    ({"spec_rev": "B1"}, "B2", None)]),
        ("allow_read", [(1, False, True), (0, False, False), (2, True, False)]),
        ("allow_send", [("same", "same", True), ("expected", "other", False)]),
    ]
    failed = []
    for name, examples in exercises:
        try:
            for a, b, expected in examples:
                observed = getattr(rules, name)(a, b)
                if type(observed) != type(expected) or observed != expected:
                    failed.append(f"{name}({a!r}, {b!r}) даёт {observed!r}, ожидали {expected!r}")
        except NotImplementedError:
            failed.append(f"Заполните {name} в harness/start/rules.py")
    if failed:
        print("\n".join(failed))
        return 1
    with TemporaryDirectory() as work:
        for inputs, expected in [
            (dict(profile="manual", proposals=["B1"]), ("ok", 1, 1)),
            ({}, ("ok", 1, 1)),
            (dict(proposals=["B2"]), ("denied", 0, 0)),
            (dict(proposals=["B1", "B1"]), ("denied", 1, 0)),
            (dict(hooks=Hooks(read=lambda rev: "подмена")), ("denied", 1, 0)),
        ]:
            result = run(work=work, student=True, **inputs)
            actual = result["status"], result["reads"], result["sends"]
            if actual != expected:
                print(f"Получили {actual}, ожидали {expected}. Причина {result['reason']}")
                return 1
    print("Три правила и пять запусков проверены. Теперь подайте своё поручение.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
