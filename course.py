"""Запуск практикума из корня курса или из архива М01."""

import argparse
import sys

from harness import attempt, live


def main(args=None):
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="action", required=True)
    for action in ("doctor", "start", "replay", "check", "stop"):
        command = commands.add_parser(action)
        command.add_argument("module", choices=["m01"])
        if action in ("check", "stop"):
            command.add_argument("id")
        if action == "start":
            command.add_argument("--scenario", choices=["lost-response", "two-purchases"],
                                  default="lost-response")
        if action == "replay":
            command.add_argument("record", choices=["A"])
    options = cli.parse_args(args)
    run = None
    try:
        if options.action == "doctor":
            if sys.version_info < (3, 11):
                raise RuntimeError("Для стенда нужен Python 3.11 или новее.")
            print("Python", sys.version.split()[0], live.doctor())
            print("Готово. Первая сборка загрузит Maven и зависимости.")
        elif options.action in ("start", "replay"):
            replay = options.action == "replay"
            run = attempt.create("lost-response" if replay else options.scenario, replay)
            print("ID", run.name)
            print("SHA256", attempt.revision())
            print(f"Заполните .runs/{run.name}/attempt.json. Код Orders менять не нужно.")
            print(f"python3 course.py check m01 {run.name}")
        elif options.action == "stop":
            run = attempt.folder(options.id)
            attempt.write(run / "closed.json", {"id": run.name, "closed": True})
            print("Попытка закрыта. Процесс завершился в конце опыта. Файлы сохранены.")
        else:
            run = attempt.folder(options.id)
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
