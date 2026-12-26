"""М09. Разбор записи, местный MCP и необязательная сессия Function Calling."""
import argparse
from copy import deepcopy
from hashlib import sha256
from http.client import HTTPException
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

if __package__:
    from .adapter import describe, fetch
else:
    from adapter import describe, fetch

UNIT = Path(__file__).resolve().parent
DECISIONS = UNIT.parents[1] / "harness" / "decisions.json"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def load(path):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "Повтор ключа в JSON")
        return obj

    require(path.is_file() and path.stat().st_size <= 65536, "Нужен файл до 64 КиБ")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("Нужен корректный JSON в UTF-8") from exc


def approved():
    item = load(DECISIONS)["B"]
    require(item["spec_rev"] == "B1" and item["source"] == "harness/specs/B1.md",
            "Нет ожидаемого решения по B. Сверьте вход из М08")
    return item


def permitted(proposal, consent):
    return (consent == approved()["spec_rev"]
            and proposal["name"] == "read_spec"
            and proposal["arguments"] == {"rev": consent})


def excerpt(document):
    item = approved()
    require(document["source"] == item["source"] and document["rev"] == item["spec_rev"],
            "Не совпали путь или редакция")
    text = document["text"]
    require(sha256(text.encode("utf-8")).hexdigest() == item["sha256"],
            "SHA-256 не совпал с решением по B. Остановите передачу")
    lines = [line for line in text.splitlines() if line.startswith("Если q непустой,")]
    require(len(lines) == 1, "Не найдена единственная строка об условии поиска")
    return {"source": document["source"], "rev": document["rev"], "quote": lines[0]}


def receipt(operation, rows):
    """Только сверка. Никакого метода повторной записи здесь нет."""
    key = operation["operation_id"]
    require(isinstance(key, str) and key and operation["rev"] == "B1"
            and operation["outcome"] == "timeout", "Проверьте поручение на сверку B1")
    require(type(operation["attempts"]) is int and operation["attempts"] == 1,
            "Ожидалась одна отправка без повтора")
    require(isinstance(rows, list), "Нужен список квитанций")
    matches = [row for row in rows if row["operation_id"] == key]
    if not matches:
        return "unknown"
    require(len(matches) == 1, "Обнаружен дубль квитанции")
    require(matches[0] == {"operation_id": key, "rev": operation["rev"], "state": "saved"},
            "Квитанция не подтверждает сохранение нужной сверки")
    return "saved"


def check(record):
    if isinstance(record, dict) and set(record) == {"proposal", "calls", "reply", "next"}:
        raise ValueError("Есть только данные чтения. Для проверки сверки нужна копия "
                         "record.json с полями operation и receipts")
    proposal = record["proposal"]
    require(isinstance(proposal["label"], str) and proposal["label"].strip()
            and permitted(proposal, "B1"), "Предложение не допущено для B1")
    calls = record["calls"]
    require(isinstance(calls, list) and len(calls) == 1, "Нужен один вызов read_spec")
    number = calls[0]["id"]
    require(type(number) in (str, int) and calls[0] == {**proposal, "id": number}
            and set(proposal) == {"label", "name", "arguments"},
            "Вызов не соответствует предложению")
    reply = record["reply"]
    require(type(reply["id"]) is type(number) and reply["id"] == number, "Чужой номер ответа")
    require(set(reply) == {"id", "rev", "source", "text"}, "Проверьте поля ответа")
    require(record["next"] == excerpt(reply), "В поле next неверная выдержка")
    require(receipt(record["operation"], record["receipts"]) == "saved",
            "Исход неизвестен. Остановить повтор и запросить квитанцию")


def offline(path):
    record = load(path or UNIT / "record.json")
    check(record)
    print("В учебной записи один вызов B1. Путь, SHA-256 и выдержка совпали.")
    if path:
        print("Проверена своя запись. Для операции найдена одна квитанция.")
        return

    broken = deepcopy(record)
    broken["next"]["quote"] = broken["next"]["quote"].replace("с учётом", "без учёта")
    try:
        check(broken)
    except ValueError as exc:
        print("Подмена выявлена.", exc)
    else:
        raise ValueError("Подмену выдержки не обнаружили")
    wrong = {"name": "read_spec", "arguments": {"rev": "B2"}}
    require(not permitted(wrong, "B1"), "Ошибочно разрешено чтение черновика")
    print("Проверка допуска отклонила B2. MCP в этом режиме не запускался.")

    operation = record["operation"]
    ledger = []
    try:
        ledger.append(record["receipts"][0])  # Одна учебная запись в памяти.
        raise TimeoutError  # Подтверждение потеряно, результат ещё не виден.
    except TimeoutError:
        require(receipt(operation, []) == "unknown", "Без квитанции успех не установлен")
        print("После отправки", operation["operation_id"], "исход неизвестен. Повтор остановлен.")
    require(receipt(operation, ledger) == "saved", "Сверка с журналом не удалась")
    print("После сверки", ledger[0], "записей", len(ledger), "повторов 0.")


def execute(proposal, consent):
    print("Хост p1", proposal)
    if not permitted(proposal, consent):
        if proposal["name"] != "read_spec" or proposal["arguments"] != {"rev": "B1"}:
            reason = "Для B разрешено только чтение read_spec с rev=B1"
        else:
            reason = "Нет согласия на чтение B1"
        raise ValueError(f"{reason}. Вызовов 0. Передачи документа нет")
    print("Хост разрешил p1 на server.py, номер запроса MCP 2.")
    document = fetch(proposal["arguments"]["rev"], trace=True)
    packet = excerpt(document)
    print("SHA-256", approved()["sha256"], "совпал. Вызовов 1.")
    print("Подготовлено для модели", json.dumps(packet, ensure_ascii=False))
    return packet


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", type=Path, help="проверить свою копию record.json")
    mode.add_argument("--mcp", choices=["B1", "B2"], help="ручное предложение, живой stdio")
    mode.add_argument("--ollama", action="store_true", help="локальная LLM и ручное согласие")
    parser.add_argument("--approve", choices=["B1"], help="один вызов read_spec(B1) на server.py")
    args = parser.parse_args()
    if args.approve and not args.mcp:
        parser.error("--approve применяется только с --mcp")
    if args.ollama:
        if __package__:
            from .local_model import session
        else:
            from local_model import session
        session(describe(trace=True), execute)
    elif args.mcp:
        describe(trace=True)
        execute({"name": "read_spec", "arguments": {"rev": args.mcp}}, args.approve)
        print("Модель не вызывалась.")
    else:
        offline(args.check)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, HTTPException, EOFError) as exc:
        sys.exit(f"Стоп. {exc}")
    except (KeyError, AttributeError, IndexError, TypeError):
        sys.exit("Стоп. Некорректная структура данных. Сверьте поля с образцом.")
