"""Local practice notebook and preflight checks. Requires Python 3.11+."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
WORK = ROOT / ".work"
ROUTE = json.loads((ROOT / "route.json").read_text(encoding="utf-8"))
UNITS = list(ROUTE)
FIELDS = ("Прогноз", "Наблюдение", "Решение", "Передача")


def note(unit):
    return WORK / unit / "decision.md"


def read(path):
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def parse(text):
    blocks = re.split(r"^##[ \t]+(.+?)[ \t]*$", text, flags=re.M)
    return {k: v.strip() for k, v in zip(blocks[1::2], blocks[2::2])}


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def choices(unit):
    if unit == "intro":
        return []
    previous = UNITS[UNITS.index(unit) - 1]
    if unit.startswith("u") or unit == "outro":
        return list(dict.fromkeys([previous, "m18"]))
    return [previous]


def record(unit):
    return json.loads(read(WORK / unit / "receipt.json") or "{}")


def current(unit):
    item = record(unit)
    if not item or item.get("unit") != unit:
        return None
    if item.get("note") != digest(read(note(unit))):
        return None
    parent = item["parent"]
    if parent == "sample":
        return item if choices(unit) else None
    if parent == "start":
        return item if not choices(unit) else None
    if parent not in choices(unit):
        return None
    source = current(parent)
    if not source or item["input"] != digest(json.dumps(source, sort_keys=True)):
        return None
    return item


def source_for(unit, sample):
    parents = choices(unit)
    if not parents:
        return "start"
    if sample:
        return "sample"
    for parent in parents:
        if current(parent):
            return parent
    raise ValueError(f"Сначала завершите {parents[-1]} командой python3 course.py check {parents[-1]}.\n"
                     f"Для отдельного разбора есть python3 course.py start {unit} --from-sample.")


def start(unit, sample=False):
    path = note(unit)
    source = path.with_name("source.txt")
    parent = read(source).strip() or source_for(unit, sample)
    if sample and parent not in ("sample", "start"):
        raise ValueError("Уже есть личная запись. Переход на образец её не заменит.")
    if parent not in ("start", "sample") and (parent not in choices(unit) or not current(parent)):
        raise ValueError(f"Проверьте запись предшественника {parent}.")
    path.parent.mkdir(parents=True, exist_ok=True)
    data = ROUTE[unit]
    if not source.exists():
        source.write_text(parent + "\n", encoding="utf-8")
    if not path.exists():
        path.write_text("# " + data["question"] + "\n\n" +
                        "".join(f"## {field}\n\n\n" for field in FIELDS), encoding="utf-8")
    print(data["name"], data["question"], data["resume"], sep="\n")
    if parent in ROUTE:
        print(f"Из {parent} вы передали", parse(read(note(parent))).get("Передача", ""), sep="\n")
    elif parent == "sample":
        print("Разбор по учебным данным. Пропущенные шаги останутся открытыми.")
        print("Если нужен сервер, из app выполните python3 reference/restore.py", data["app"])
    print(f"Задание в units/{unit}/README.md\nВаша запись в .work/{unit}/decision.md")


def lab(unit, verbose=True):
    script = ROOT / "units" / unit / "lab.py"
    try:
        job = subprocess.run([sys.executable, "-B", str(script)], cwd=ROOT, timeout=30,
                             capture_output=True, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"{unit} выполняется дольше 30 с.") from exc
    if verbose or job.returncode:
        print(job.stdout, end="")
        print(job.stderr, end="", file=sys.stderr)
    if job.returncode:
        raise ValueError(f"{unit} не прошёл контрольный пример.")


def check(unit, mode):
    path = note(unit)
    parent = read(path.with_name("source.txt")).strip()
    if not parent or not path.is_file():
        raise ValueError(f"Сначала выполните python3 course.py start {unit}.")
    text = read(path)
    fields = parse(text)
    missing = [k for k in FIELDS if not fields.get(k)]
    if missing:
        raise ValueError("Заполните разделы в decision.md\n" + ", ".join(missing))
    source = None
    if parent not in ("start", "sample"):
        if parent not in choices(unit) or not (source := current(parent)):
            raise ValueError(f"Обновите запись {parent} и перепроверьте вывод.")
    elif (parent == "start") != (unit == "intro"):
        raise ValueError("Проверьте источник входных данных.")
    lab(unit)
    item = dict(unit=unit, parent=parent, note=digest(text), mode=mode,
                input=digest(json.dumps(source, sort_keys=True)),
                example=parent == "sample" or bool(source and source.get("example")))
    path.with_name("receipt.json").write_text(json.dumps(item, indent=2) + "\n", encoding="utf-8")
    print("Контрольный пример воспроизведён. Четыре поля заполнены.")
    print("Вывод, код и реальный вызов сервиса проверьте по критериям урока.")
    if unit != UNITS[-1]:
        print("Далее python3 course.py start", UNITS[UNITS.index(unit) + 1])
    if unit == "m18":
        print("Короткий путь сразу к заключению: python3 course.py start outro")


def status():
    for unit in UNITS:
        state = "открыто" if note(unit).exists() else "нет записи"
        if item := current(unit):
            state = "запись проверена, " + item["mode"]
            if item["example"]:
                state += ", есть вход по образцу"
        elif record(unit):
            state = "изменился вход или запись, сверьте снова"
        print(f"{unit:6} {state}")


def doctor():
    print(sys.version.split()[0], "Python")
    for name in ("git", "java", "ollama", "docker"):
        print(name, "есть в PATH" if shutil.which(name) else "нет в PATH")
    print("Для разбора сохранённых данных нужен только Python. Доступность сервисов не проверялась.")
    lab("intro", verbose=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("status", "doctor", "verify"):
        commands.add_parser(name)
    for name in ("start", "check"):
        cmd = commands.add_parser(name)
        cmd.add_argument("unit", choices=UNITS)
        if name == "start":
            cmd.add_argument("--from-sample", action="store_true")
        else:
            cmd.add_argument("--mode", choices=["record", "live", "mixed"], default="record")
    args = parser.parse_args()
    try:
        if args.action == "start":
            start(args.unit, args.from_sample)
        elif args.action == "check":
            check(args.unit, args.mode)
        elif args.action == "status":
            status()
        elif args.action == "doctor":
            doctor()
        else:
            for unit in UNITS:
                lab(unit, verbose=False)
                print(unit, "OK")
            print(len(UNITS), "контрольных примеров. Личные решения не оценивались.")
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
