"""Confirm that a passing suite detects a specific change in behaviour."""
import argparse
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

from restore import restore


# Each mutation affects only the temporary reference, never the student's tree.
MUTATIONS = {
    "A": (
        "new Note(id, title, body);",
        "new Note(id, title, body.strip());",
        "trimsOnlyAsciiSpacesAroundTitleOnBothPaths",
    ),
    "B": (
        "note.title().contains(q)",
        "(note.title().contains(q) || note.body().contains(q))",
        "filtersCaseSensitiveSubstringsOfTitleInIdOrder",
    ),
    "C": (
        ".filter(note -> q == null || note.title().contains(q))\n                .limit(limit)",
        ".limit(limit)\n                .filter(note -> q == null || note.title().contains(q))",
        "limitsTheFilteredSequenceAndKeepsTheOriginalWithoutLimit",
    ),
}


def run(stage, offline=False):
    target = restore(stage)
    print(f"Копия {target}", flush=True)
    wrapper = "mvnw.cmd" if sys.platform == "win32" else "mvnw"
    command = [str(target / wrapper), "-B", "-q"]
    if offline:
        command.append("-o")
    command.append("test")
    subprocess.run(command, cwd=target, check=True)
    print("Контрольная версия прошла проверки.", flush=True)

    source = target / "src/main/java/notes/NotesController.java"
    original = source.read_text(encoding="utf-8")
    good, defect, expected = MUTATIONS[stage]
    if original.count(good) != 1:
        raise SystemExit("Не удалось однозначно определить место изменения.")
    source.write_text(original.replace(good, defect), encoding="utf-8")

    log = target / "defect.log"
    with log.open("wb") as stream:
        result = subprocess.run(command, cwd=target, stdout=stream, stderr=subprocess.STDOUT)
    report = target / "target/surefire-reports/TEST-notes.NotesApiTest.xml"
    if result.returncode == 0:
        raise SystemExit("Тесты пропустили ошибку.")
    tests = ET.parse(report).getroot()
    failed = [case.get("name") for case in tests.findall("testcase") if case.find("failure") is not None]
    if failed != [expected] or tests.get("errors") != "0":
        raise SystemExit(f"Неожиданный сбой. Проверьте {log}.")
    print(f"Ошибка обнаружена в {expected}. Подробности в {log}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=str.upper, choices=MUTATIONS)
    parser.add_argument("--offline", action="store_true", help="Use only cached dependencies.")
    args = parser.parse_args()
    run(args.stage, args.offline)
