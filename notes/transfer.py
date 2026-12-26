"""Move only the learner's reviewed notes, never the whole work directory."""
import argparse
import json
from pathlib import Path
import re
import sys
import course

FILES = ("decision.md", "source.txt", "receipt.json")
SECRET = re.compile(r"(?i)(?:BEGIN .*PRIVATE KEY|bearer\s+\S+|(?:password|token|secret|api[_-]?key)\s*[:=]\s*\S+|gh[pousr]_[\w-]{15,}|sk-[\w-]{15,}|hvs\.[\w-]{10,})")


def validate(data):
    if not isinstance(data, dict) or not data:
        raise ValueError("Нет записей.")
    for unit, files in data.items():
        if unit not in course.UNITS or not isinstance(files, dict) or "decision.md" not in files:
            raise ValueError("Неизвестный раздел.")
        for name, value in files.items():
            if name not in FILES or not isinstance(value, str) or len(value) > 65536:
                raise ValueError("Неверное имя или слишком большой файл.")
            if SECRET.search(value):
                raise ValueError(f"{unit}/{name} может содержать секрет. Уберите его.")
        source = files.get("source.txt", "").strip()
        if source not in (["start"] if unit == "intro" else ["sample"] + course.choices(unit)):
            raise ValueError(f"Проверьте вход {unit}.")
        if "receipt.json" in files:
            receipt = json.loads(files["receipt.json"])
            if (not isinstance(receipt, dict)
                    or set(receipt) != {"unit", "parent", "note", "mode", "input", "example"}
                    or receipt.get("unit") != unit or receipt.get("parent") != source
                    or type(receipt["example"]) is not bool
                    or any(not isinstance(receipt[key], str) or not re.fullmatch("[0-9a-f]{64}", receipt[key])
                           for key in ("note", "input"))):
                raise ValueError(f"Проверьте квитанцию {unit}.")
            if receipt.get("mode") not in ("live", "mixed", "record"):
                raise ValueError(f"Проверьте режим {unit}.")


def pack(output):
    files = {}
    for unit in course.UNITS:
        folder = course.WORK / unit
        if not course.note(unit).exists():
            continue
        if folder.is_symlink() or course.WORK.is_symlink() or any((folder / f).is_symlink() for f in FILES):
            raise ValueError("Ссылки на чужие файлы запрещены.")
        files[unit] = {f: course.read(folder / f) for f in FILES if (folder / f).is_file()}
    validate(files)
    with output.open("x", encoding="utf-8") as fh:
        json.dump(files, fh, ensure_ascii=False, indent=2)
    print(f"Записей {len(files)}. Проверьте содержимое вручную до переноса.")


def unpack(source):
    if source.stat().st_size > 8_000_000:
        raise ValueError("Превышен размер файла.")
    data = json.loads(source.read_text(encoding="utf-8"))
    validate(data)
    if course.WORK.is_symlink() or any((course.WORK / u).exists() or
                                       (course.WORK / u).is_symlink() for u in data):
        raise ValueError("Распакуйте в новой рабочей копии без записей.")
    for unit, files in data.items():
        folder = course.WORK / unit
        folder.mkdir(parents=True)
        for name, value in files.items():
            with (folder / name).open("x", encoding="utf-8") as fh:
                fh.write(value)
    course.status()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("pack", "unpack"))
    cli.add_argument("path", type=Path)
    args = cli.parse_args()
    try:
        (pack if args.action == "pack" else unpack)(args.path)
    except (OSError, ValueError) as exc:
        cli.exit(1, str(exc) + "\n")
