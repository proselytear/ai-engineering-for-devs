"""Запуск практикума из корня курса или из архива модуля."""

import argparse
import sys

from pathlib import Path

ROOT = Path(__file__).resolve().parent
AVAILABLE = tuple(name for name in ("m01", "m02") if (ROOT / "modules" / name).is_dir())


def main(args=None):
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="action", required=True)
    for action in ("doctor", "start", "replay", "check", "stop"):
        command = commands.add_parser(action)
        command.add_argument("module", choices=AVAILABLE)
        if action in ("check", "stop"):
            command.add_argument("id")
        if action == "start":
            command.add_argument("--scenario", choices=["lost-response", "two-purchases"],
                                 help="Только для М01")
        if action == "replay":
            command.add_argument("record", choices=["A", "B", "C"])
    options = cli.parse_args(args)
    if options.module == "m02":
        if getattr(options, "scenario", None):
            cli.error("--scenario относится к М01. Для М02 выполните start m02 или replay m02 B.")
        from harness import m02
        return m02.main(options)
    if options.action == "replay" and options.record != "A":
        cli.error("Для М01 есть только запись A.")
    from harness import attempt, live
    run = None
    try:
        if options.action == "doctor":
            if sys.version_info < (3, 11):
                raise RuntimeError("Для стенда нужен Python 3.11 или новее.")
            print("Python", sys.version.split()[0], live.doctor())
            print("Готово. Первая сборка загрузит Maven и зависимости.")
        elif options.action in ("start", "replay"):
            replay = options.action == "replay"
            run = attempt.create("lost-response" if replay else options.scenario or "lost-response", replay)
            print("ID", run.name)
            print("SHA256", attempt.revision())
            print(f"Заполните .runs/{run.name}/attempt.json. Код Orders менять не нужно.")
            print(f"python3 course.py check m01 {run.name}")
        else:
            candidate = attempt.folder(options.id)
            card = attempt.read(candidate / "attempt.json")
            if isinstance(card, dict) and card.get("task") == "m02":
                raise ValueError(f"Эта попытка относится к М02. Выполните {options.action} m02 {options.id}.")
            if options.action == "stop":
                if not isinstance(card, dict) or card.get("task") != "m01" or card.get("id") != options.id:
                    raise ValueError("Проверьте карточку М01.")
                attempt.write(candidate / "closed.json", {"id": candidate.name, "closed": True})
                print("Попытка закрыта. Процесс завершился в конце опыта. Файлы сохранены.")
                return 0
            run = candidate
            result = attempt.check(run)
            print(result["status"], f".runs/{run.name}/report.json")
            if result["differences"]:
                d = result["differences"][0]
                print(f"{d['source']}, {d['field']}. Ожидалось {d['expected']}, получено {d['actual']}.")
            print(result["next"])
            return int(bool(result["differences"]))
        return 0
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"ERROR. {exc}", file=sys.stderr)
        if options.action == "check" and run is not None:
            try:
                attempt.write(run / "report.json", {
                    "id": run.name, "status": "ERROR", "reason": str(exc),
                    "next": "Проверьте формат и комплектность исходных файлов."
                })
            except (OSError, ValueError):
                print("Не удалось записать report.json.", file=sys.stderr)
        print("Без установки откройте modules/m01/check.md.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
