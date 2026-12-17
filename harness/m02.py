"""Запуск М02. В рабочей папке можно менять ответы и собственные решения."""

import hashlib
import json
import re
import secrets
import sys
import tempfile
from pathlib import Path

from evals.m02 import classify, decode, index_evidence, validate_schema

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "modules/m02"
RUNS = ROOT / ".runs"
VERSION = "m02-v1.0.0"
RECORDS = ("A", "B", "C")
SCHEMA = "response.schema.json"
EVIDENCE = "evidence.json"


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Проверьте файл {path.name}. Ссылки не допускаются.")
    return path.read_bytes()


def _write(path, value):
    if path.is_symlink():
        raise ValueError(f"Вместо {path.name} обнаружена ссылка.")
    data = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False).encode() + b"\n"
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(data)
    try:
        Path(temp.name).replace(path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def revision():
    digest = hashlib.sha256()
    for name in ("course.py", "harness/m02.py", "evals/m02.py"):
        digest.update(name.encode())
        digest.update(hashlib.sha256(_read(ROOT / name)).digest())
    return digest.hexdigest()


def _inputs(records):
    if MODULE.is_symlink() or (MODULE / "data").is_symlink() or MODULE.parent.is_symlink():
        raise ValueError("Проверьте расположение данных М02.")
    data = {SCHEMA: _read(MODULE / SCHEMA), EVIDENCE: _read(MODULE / "data" / EVIDENCE)}
    for record in records:
        if record not in RECORDS:
            raise ValueError("Выберите ответ A, B или C.")
        name = f"{record}.json"
        data[name] = _read(MODULE / "data" / name)
    schema = decode(data[SCHEMA])
    validate_schema(schema)
    evidence = index_evidence(decode(data[EVIDENCE]))
    return data, schema, evidence


def create(record=None):
    records = list(RECORDS) if record is None else [record]
    data, _, _ = _inputs(records)
    if RUNS.is_symlink():
        raise ValueError("Каталог .runs не должен быть ссылкой.")
    run = RUNS / secrets.token_hex(6)
    hashes = {name: _sha(raw) for name, raw in data.items()}
    card = {
        "id": run.name, "task": "m02", "version": VERSION, "sourceSha256": revision(),
        "mode": "start" if record is None else "replay", "records": records, "files": hashes,
        "reviewSha256": {name: hashes[f"{name}.json"] for name in records},
        "reviews": {name: {"decision": "", "reason": ""} for name in records},
    }
    run.mkdir(parents=True, mode=0o700)
    for name, raw in data.items():
        with (run / name).open("xb") as target:
            target.write(raw)
    _write(run / "attempt.json", card)
    return run


def folder(run_id):
    if not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{12}", run_id):
        raise ValueError("Номер попытки состоит из 12 знаков 0-9 и a-f.")
    run = RUNS / run_id
    if RUNS.is_symlink() or run.is_symlink() or not run.is_dir():
        raise ValueError("Проверьте номер попытки М02 в каталоге .runs.")
    card = decode(_read(run / "attempt.json"))
    if (not isinstance(card, dict) or card.get("id") != run_id
            or card.get("task") != "m02" or card.get("version") != VERSION):
        raise ValueError("Номер, модуль или версия карточки не совпадают с запуском М02.")
    return run, card


def _records(card):
    records = card.get("records")
    if card.get("mode") == "start" and records == list(RECORDS):
        return records
    if (card.get("mode") == "replay" and isinstance(records, list)
            and len(records) == 1 and records[0] in RECORDS):
        return records
    raise ValueError("В карточке изменены mode или records.")


def _review(name, card, result):
    entry = card["reviews"][name]
    saved = card["reviewSha256"][name]
    if not isinstance(saved, str) or not re.fullmatch("[a-f0-9]{64}", saved):
        raise ValueError(f"Проверьте reviewSha256.{name}.")
    if not isinstance(entry, dict) or set(entry) != {"decision", "reason"}:
        raise ValueError(f"В reviews.{name} нужны decision и reason.")
    decision, reason = entry["decision"], entry["reason"]
    if decision == "" and reason == "":
        return None
    if decision not in ("supported", "unsupported") or not isinstance(reason, str) or not reason.strip():
        raise ValueError(f"В reviews.{name} укажите supported или unsupported и объясните решение в reason.")
    if saved != result["responseSha256"]:
        raise ValueError(f"{name}.json изменён после сверки. Очистите обе строки reviews.{name}, "
                         "повторите check и заново оцените ответ.")
    if result["status"] != "REVIEW":
        raise ValueError(f"Сначала исправьте {name}.json. Для проверки оставьте обе строки reviews.{name} пустыми.")
    return entry


def check(run, card):
    records = _records(card)
    originals, schema, evidence = _inputs(records)
    if card.get("files") != {key: _sha(raw) for key, raw in originals.items()}:
        raise ValueError("Сверьте files с исходным комплектом ответов, схемы и источников.")
    if card.get("sourceSha256") != revision():
        raise ValueError("Изменился код проверки или sourceSha256. Откройте исходную версию курса.")
    for name in (SCHEMA, EVIDENCE):
        if _read(run / name) != originals[name]:
            raise ValueError(f"Изменён {name}. Восстановите файл из материалов М02.")
    for key in ("reviews", "reviewSha256"):
        if not isinstance(card.get(key), dict) or set(card[key]) != set(records):
            raise ValueError(f"Список ответов в {key} не совпадает с records.")

    results = {}
    for name in records:
        raw = _read(run / f"{name}.json")
        result = classify(raw, schema, evidence)
        result["responseSha256"] = _sha(raw)
        result["manual"] = _review(name, card, result)
        results[name] = result

    # После редактирования назначаем новый SHA только для незаполненных решений.
    current = {name: result["responseSha256"] for name, result in results.items()}
    if current != card["reviewSha256"]:
        if decode(_read(run / "attempt.json")) != card:
            raise ValueError("Карточка изменилась во время проверки. Повторите check.")
        _write(run / "attempt.json", {**card, "reviewSha256": current})
    report = {
        "id": run.name, "task": "m02", "version": VERSION, "sourceSha256": card["sourceSha256"],
        "schemaSha256": card["files"][SCHEMA], "evidenceSha256": card["files"][EVIDENCE],
        "results": results,
    }
    _write(run / "report.json", report)
    return report


def main(options):
    run = None
    try:
        if options.action == "doctor":
            if sys.version_info < (3, 11):
                raise ValueError("Нужен Python 3.11 или новее.")
            _inputs(RECORDS)
            print("Python", sys.version.split()[0], VERSION, "SHA256", revision())
            print("Схема, список источников и три файла ответов доступны.")
            return 0
        if options.action in ("start", "replay"):
            run = create(options.record if options.action == "replay" else None)
            print("ID", run.name)
            print(VERSION, "SHA256", revision())
            print(f"Откройте .runs/{run.name}/attempt.json и файлы ответов рядом с ним.")
            print(f"python3 course.py check m02 {run.name}")
            return 0
        run, card = folder(options.id)
        if options.action == "stop":
            _write(run / "closed.json", {"id": run.name, "task": "m02", "closed": True})
            print("Попытка закрыта. Ответы и решения сохранены.")
            return 0

        report = check(run, card)
        for name, result in report["results"].items():
            print(name, result["status"], *result["issues"])
            manual = result["manual"]
            if manual:
                print("Решение участника", manual["decision"], manual["reason"])
            elif result["status"] == "REVIEW":
                print(f"Сверьте claim с каждой строкой в sources. Заполните reviews.{name} в attempt.json.")
        print(f".runs/{run.name}/report.json")
        return int(any(row["status"] != "REVIEW" for row in report["results"].values()))
    except (ValueError, OSError) as exc:
        message = exc.strerror if isinstance(exc, OSError) else str(exc)
        print("ERROR.", message, file=sys.stderr)
        if options.action == "check" and run is not None:
            try:
                _write(run / "report.json", {"id": run.name, "task": "m02", "version": VERSION,
                                             "status": "ERROR", "reason": message})
            except (OSError, ValueError):
                print("Не удалось сохранить report.json.", file=sys.stderr)
        return 2
