"""Сохраняет наблюдения и отделяет их от выводов ученика."""

import hashlib
import json
import re
import secrets
from pathlib import Path

from evals.m01 import differences
from harness import live

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "modules/m01/data"
RUNS = ROOT / ".runs"
VERSION = "m01-v1.0.0"
FILES = ("before.json", "client.jsonl", "server.jsonl", "orders.json")


def write(path, value):
    if path.is_symlink():
        raise ValueError(f"Недопустимая ссылка {path.name}")
    text = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
    path.write_text(text + "\n", encoding="utf-8")


def read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Проверьте файл {path.name}")
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".jsonl":
        return [json.loads(row) for row in text.splitlines()]
    return json.loads(text)


def folder(run_id):
    run = RUNS / run_id
    if (not re.fullmatch(r"[a-f0-9]{12}", run_id) or RUNS.is_symlink()
            or run.is_symlink() or not run.is_dir()):
        raise ValueError("Укажите номер своей попытки из каталога .runs")
    return run


def revision():
    digest = hashlib.sha256()
    paths = [ROOT / "orders/pom.xml", ROOT / "course.py", ROOT / "evals/m01.py",
             *sorted((ROOT / "orders/src").rglob("*")), *sorted((ROOT / "harness").glob("*.py"))]
    for path in paths:
        if path.is_file() and not path.name.startswith("."):
            digest.update(path.relative_to(ROOT).as_posix().encode())
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def create(scenario, replay=False):
    if scenario not in ("lost-response", "two-purchases") or RUNS.is_symlink():
        raise ValueError("Проверьте сценарий и каталог .runs")
    source = DATA / scenario
    facts = None if replay else live.run(scenario)
    run = RUNS / secrets.token_hex(6)
    run.mkdir(parents=True, mode=0o700)
    for name in FILES:
        path = run / name
        if replay:
            path.write_bytes((source / name).read_bytes())
        elif path.suffix == ".jsonl":
            rows = (json.dumps(row, separators=(",", ":")) for row in facts[path.stem])
            path.write_text("\n".join(rows) + "\n", encoding="utf-8")
        else:
            write(path, facts[path.stem])
    answer = (source / "agent-A.txt").read_text(encoding="utf-8")
    (run / "agent-A.txt").write_text(answer, encoding="utf-8")
    hashes = {name: hashlib.sha256((run / name).read_bytes()).hexdigest() for name in FILES}
    write(run / "attempt.json", {
        "id": run.name, "task": "m01", "version": VERSION, "sourceSha256": revision(),
        "mode": "replay" if replay else "start", "scenario": scenario,
        "input": {"method": "POST", "path": "/orders", "requests": ["r1", "r2"],
                  "body": {"sku": "BOOK", "quantity": 2}},
        "files": hashes, "answer": answer.strip(), "forecast": "", "observations": [],
        "hypotheses": ["", ""], "question": "", "verdict": ""
    })
    return run


def check(run):
    meta = read(run / "attempt.json")
    if (not isinstance(meta, dict) or meta.get("id") != run.name
            or meta.get("task") != "m01" or meta.get("version") != VERSION):
        raise ValueError("Номер, задача или версия карточки не совпадают с запуском")
    facts = {Path(name).stem: read(run / name) for name in FILES}
    scenario = meta.get("scenario")
    delta = list(differences(scenario, facts))
    report = {
        "id": run.name, "version": VERSION, "scenario": scenario,
        "sourceSha256": meta.get("sourceSha256"), "checkSha256": revision(),
        "status": "FAIL" if delta else "PASS",
        "before": facts["before"], "after": facts["orders"],
        "expected": {"orders": [41, 42], "client": [
            "timeout" if scenario == "lost-response" else 201, 201]},
        "actual": {"orders": [r.get("id") if isinstance(r, dict) else None for r in facts["orders"]],
                   "client": [r.get("result") if isinstance(r, dict) else None for r in facts["client"]]},
        "evidence": list(FILES), "differences": delta,
        "next": ("Проверьте первую разницу по журналам. Повторите запуск в новой папке."
                 if delta else "Сверьте две версии намерения по modules/m01/check.md.")
    }
    write(run / "report.json", report)
    return report
