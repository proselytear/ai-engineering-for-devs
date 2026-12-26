"""Local practice notebook and preflight checks. Requires Python 3.11+."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
WORK = ROOT / ".work"
ROUTE = json.loads((ROOT / "route.json").read_text(encoding="utf-8"))
UNITS = list(ROUTE)
FIELDS = ("Прогноз", "Наблюдение", "Решение", "Передача")
MODES = ("record", "live", "mixed")


def note(unit):
    return WORK / unit / "decision.md"


def read(path):
    try:
        return path.read_text(encoding="utf-8") if path.is_file() else ""
    except UnicodeDecodeError as exc:
        raise ValueError(f"Восстановите {path.parent.name}/{path.name} в кодировке UTF-8.") from exc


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


def valid_parent(unit, parent):
    if unit == "intro":
        return parent == "start"
    return parent == "sample" or parent in choices(unit)


def decode_receipt(unit, text):
    try:
        item = json.loads(text)
    except ValueError:
        return None
    if (not isinstance(item, dict)
            or set(item) != {"unit", "parent", "note", "mode", "input", "example"}
            or item["unit"] != unit or not valid_parent(unit, item["parent"])
            or item["mode"] not in MODES or type(item["example"]) is not bool
            or any(not isinstance(item[key], str) or not re.fullmatch("[0-9a-f]{64}", item[key])
                   for key in ("note", "input"))):
        return None
    return item


def record(unit):
    try:
        return decode_receipt(unit, read(WORK / unit / "receipt.json"))
    except ValueError:
        return None


def from_example(parent, source):
    return parent == "sample" or bool(source and source["example"])


def receipt(unit, parent, text, mode, source):
    return dict(unit=unit, parent=parent, note=digest(text), mode=mode,
                input=digest(json.dumps(source, sort_keys=True)),
                example=from_example(parent, source))


def current(unit):
    item = record(unit)
    if not item or not note(unit).is_file():
        return None
    parent = item["parent"]
    try:
        text = read(note(unit))
        if parent != read(WORK / unit / "source.txt").strip():
            return None
    except ValueError:
        return None
    source = current(parent) if parent in ROUTE else None
    if parent in ROUTE and not source:
        return None
    if item != receipt(unit, parent, text, item["mode"], source):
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
            if (parent == "m18" and parents[0] != parent
                    and (note(parents[0]).exists() or (WORK / parents[0] / "receipt.json").exists())):
                previous = parents[0]
                raise ValueError(f"Запись {previous} начата или устарела. Сверьте её и выполните "
                                 f"python3 course.py check {previous}. Для отдельного входа выберите "
                                 f"python3 course.py start {unit} --from-m18 или "
                                 f"python3 course.py start {unit} --from-sample.")
            return parent
    raise ValueError(f"Сначала завершите {parents[-1]} командой python3 course.py check {parents[-1]}.\n"
                     f"Для отдельного разбора есть python3 course.py start {unit} --from-sample.")


def decode_opening(unit, text):
    """Keep the original choice independent of the editable source until first check."""
    data = json.loads(text)
    if (not isinstance(data, dict) or set(data) != {"unit", "parent", "example"}
            or data["unit"] != unit or not valid_parent(unit, data["parent"])
            or type(data["example"]) is not bool):
        raise ValueError(f"Проверьте .work/{unit}/opening.json.")
    return data


def opening(unit):
    path = WORK / unit / "opening.json"
    if not path.exists():
        return None
    try:
        return decode_opening(unit, read(path))
    except ValueError as exc:
        raise ValueError(f"Восстановите .work/{unit}/opening.json из резервной копии.") from exc


def remember(unit, parent, example):
    path = WORK / unit / "opening.json"
    with path.open("x", encoding="utf-8") as fh:
        json.dump(dict(unit=unit, parent=parent, example=example), fh)
        fh.write("\n")


def saved_parent(unit, *, recover=False):
    parent = read(WORK / unit / "source.txt").strip()
    checked = record(unit)
    item = checked or opening(unit)
    if item and parent and parent != item["parent"]:
        raise ValueError(f"Вход расходится с сохранённым выбором. Сверьте свою запись и восстановите "
                         f".work/{unit}/source.txt из резервной копии. Ожидалось {item['parent']}.")
    if item and not parent:
        if not recover:
            raise ValueError(f"Нет входа в source.txt. Повторите python3 course.py start {unit}.")
        parent = item["parent"]
    if parent and not valid_parent(unit, parent):
        raise ValueError(f"Проверьте источник в .work/{unit}/source.txt.")
    if item and not checked:
        previous = current(parent) if parent in ROUTE else None
        if parent in ROUTE and not previous:
            raise ValueError(f"Сверьте запись {parent} и выполните python3 course.py check {parent}.")
        if item["example"] != from_example(parent, previous):
            raise ValueError(f"Изменился признак образца. Восстановите исходную цепочку для {unit}.")
    return parent


def start(unit, sample=False, from_m18=False):
    if from_m18 and "m18" not in choices(unit):
        raise ValueError("Вход от М18 доступен для углублений и заключения.")
    path = note(unit)
    source = path.with_name("source.txt")
    parent = saved_parent(unit, recover=True)
    if not parent:
        parent = "m18" if from_m18 else source_for(unit, sample)
    if sample and parent not in ("sample", "start"):
        raise ValueError("Уже есть личная запись. Переход на образец её не заменит.")
    if from_m18 and parent != "m18":
        raise ValueError(f"Для {unit} уже выбран вход {parent}. Запись сохранена без изменений.")
    previous = current(parent) if parent in ROUTE else None
    if parent in ROUTE and not previous:
        raise ValueError(f"Сверьте запись {parent} и выполните python3 course.py check {parent}.")
    path.parent.mkdir(parents=True, exist_ok=True)
    data = ROUTE[unit]
    if not record(unit) and not opening(unit):
        remember(unit, parent, from_example(parent, previous))
    if not read(source).strip():
        source.write_text(parent + "\n", encoding="utf-8")
    if not path.exists():
        path.write_text("# " + data["question"] + "\n\n" +
                        "".join(f"## {field}\n\n\n" for field in FIELDS), encoding="utf-8")
    print(data["name"], data["question"], data["resume"], sep="\n")
    if parent in ROUTE:
        if previous["example"]:
            print("В предыдущих шагах есть вход по образцу.")
        print(f"Из {parent} вы передали", parse(read(note(parent))).get("Передача", ""), sep="\n")
    elif parent == "sample":
        print("Разбор по учебным данным. Пропущенные шаги останутся открытыми.")
        if unit == "m05":
            print("Для своего запуска нужна версия START в app текущей копии. Сверьтесь с units/m05/README.md.")
        else:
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
    parent = saved_parent(unit)
    if not parent or not path.is_file():
        raise ValueError(f"Сначала выполните python3 course.py start {unit}.")
    text = read(path)
    fields = parse(text)
    missing = [k for k in FIELDS if not fields.get(k)]
    if missing:
        raise ValueError("Заполните разделы в decision.md\n" + ", ".join(missing))
    source = current(parent) if parent in ROUTE else None
    if parent in ROUTE and not source:
        raise ValueError(f"Обновите запись {parent} и перепроверьте вывод.")
    lab(unit)
    if parent != saved_parent(unit):
        raise ValueError(f"Источник изменился во время проверки. Сверьте .work/{unit}/source.txt.")
    item = receipt(unit, parent, text, mode, source)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        pending = Path(temp) / "receipt.json"
        pending.write_text(json.dumps(item, indent=2) + "\n", encoding="utf-8")
        pending.replace(path.with_name("receipt.json"))
    path.with_name("opening.json").unlink(missing_ok=True)
    print("Контрольный пример воспроизведён. Четыре поля заполнены.")
    print("Вывод, код и реальный вызов сервиса проверьте по критериям урока.")
    if unit != UNITS[-1]:
        print("Далее python3 course.py start", UNITS[UNITS.index(unit) + 1])
    if unit == "m18":
        print("Сразу к заключению\npython3 course.py start outro --from-m18")
        print("Отдельное углубление, например У04\npython3 course.py start u04 --from-m18")


def progress(unit):
    if item := current(unit):
        state = "запись проверена, " + item["mode"]
        return state + (", есть вход по образцу" if item["example"] else "")
    parent = saved_parent(unit)
    read(note(unit))  # Уточнить, читается ли сама запись, прежде чем советовать проверку.
    if (WORK / unit / "receipt.json").is_file():
        if not record(unit):
            return f"повреждена квитанция, сверьте запись и повторите python3 course.py check {unit}"
        return f"изменился вход или запись, сверьте снова через python3 course.py start {unit}"
    if not note(unit).is_file():
        return "нет записи"
    return "открыто по образцу" if parent == "sample" or (opening(unit) or {}).get("example") else "открыто"


def status():
    for unit in UNITS:
        try:
            state = progress(unit)
        except (OSError, ValueError) as exc:
            state = str(exc)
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
            group = cmd.add_mutually_exclusive_group()
            group.add_argument("--from-sample", action="store_true", help="начать с учебного примера")
            group.add_argument("--from-m18", action="store_true", help="начать углубление или заключение от М18")
        else:
            cmd.add_argument("--mode", choices=MODES, default="record")
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        warning = (f"Сейчас используется Python {sys.version.split()[0]}. Нужен Python 3.11 или новее. "
                   "Проверьте версию и замените python3 во всех командах, например на python3.14.")
        if args.action in ("doctor", "verify"):
            parser.exit(1, warning + "\n")
        print(warning, file=sys.stderr)
    try:
        if args.action == "start":
            start(args.unit, args.from_sample, args.from_m18)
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
