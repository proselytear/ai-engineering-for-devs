"""Офлайн-проверка двух пар запросов М03. Файлы только читаются."""
import argparse
import json
from pathlib import Path
import re


HERE = Path(__file__).resolve().parent


def require(ok, message):
    if not ok:
        raise ValueError(message)


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def source():
    record = json.loads((HERE / "record.json").read_text(encoding="utf-8"))
    sent = {"title": "  ", "body": "draft"}
    returned = {"id": 1, **sent}
    expected = {
        "version": "START",
        "write": {"method": "POST", "path": "/notes", "request": sent,
                  "status": 201, "response": returned},
        "read": {"method": "GET", "path": "/notes/1", "status": 200, "response": returned},
    }
    require(compact(record) == compact(expected), "Сверьте record.json с исходной записью START из введения.")
    return record["write"], record["read"]


def short(write, keep):
    """Ответ оставляем без id, если его не выбрали специально."""
    reply = dict(write["response"])
    if "id" not in keep:
        del reply["id"]
    lines = ["Метод " + (write["method"] if "method" in keep else "?")]
    if "path" in keep:
        lines.append(write["path"])
    lines.append("Запрос " + compact(write["request"]))
    if "status" in keep:
        lines.append(f'HTTP {write["status"]}')
    lines.append("Ответ " + compact(reply))
    return lines


def alternative(write):
    # Мысленная проверка при уже существующем id. В исходной записи PUT нет.
    return dict(write, method="PUT", path="/notes/1", status=200)


def pair(folder, first, second):
    parts = []
    for name in (first, second):
        path = folder / name
        require(path.is_file(), f"Нет файла {name}. Проверьте каталог с четырьмя запросами.")
        with path.open(encoding="utf-8") as file:
            text = file.read(1025)
        require(0 < len(text.encode("utf-8")) <= 1024, f"{name}: предел 1024 байта UTF-8.")
        prompt, sep, facts = text.partition("\n\nЗапись START\n")
        require(sep and prompt.strip(), f"{name}: после поручения оставьте пустую строку и «Запись START».")
        parts.append((prompt, facts.removesuffix("\n").split("\n")))
    (question, full), (other, hidden) = parts
    require(question == other, f"В {first} и {second} изменилось само поручение.")
    return question, full, hidden


def check(folder, write, read):
    question, visible, masked = pair(folder, "a.txt", "b.txt")
    clues = (r"\b(?:POST|PUT|201|200)\b|/notes|"
             r"\b(?:создали|заменили|обновили|создание|замена|обновление)\b")
    require(not re.search(clues, question, re.I),
            "Проверьте подсказки в вопросе о методе. Уберите названия операций, адреса и статусы.")
    if re.search(r"\b(?:созда|замен|обнов)", question, re.I):
        print("Проверьте вручную, не подсказывают ли слова о создании или замене метод записи.")
    require(visible == short(write, {"method"}), "a.txt: сверьте метод и оба набора полей с START.")
    require(masked == short(write, set()), "b.txt: скройте только метод. Проверьте подсказки и пробелы.")
    require(masked == short(alternative(write), set()), "Сокращения POST и PUT различаются.")
    print("В a.txt виден метод. После сокращения POST и возможный PUT выглядят одинаково.")

    question, full, hidden = pair(folder, "with-get.txt", "without-get.txt")
    require(not re.search(r'\bHTTP\s+200\s*\{', question, re.I),
            "В поручении есть ответ HTTP 200 с телом. Уберите его из обоих вопросов о чтении.")
    common = [f'{write["method"]} {write["path"]}', compact(write["request"]),
              f'HTTP {write["status"]} {compact(write["response"])}',
              f'GET /notes/{write["response"]["id"]}']
    require(hidden == common, "Сверьте POST и адрес GET. В короткой записи нет ответа GET.")
    require(full == common + [f'HTTP {read["status"]} {compact(read["response"])}'],
            "После общего начала нужен ровно один ответ GET из START. Сверьте id и title.")
    print("POST и адрес GET совпали. В блоке данных только первого входа есть ответ GET.")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--keep", nargs="+", choices=("method", "id", "status", "path"),
                      help="добавить поля к короткой записи и проверить, различимы ли методы")
    mode.add_argument("--folder", type=Path, help="каталог со своими четырьмя запросами")
    args = cli.parse_args()
    try:
        write, read = source()
        if args.keep:
            left = short(write, args.keep)
            right = short(alternative(write), args.keep)
            print("Из наблюдения START", *left, "Из возможной замены", *right, sep="\n")
            require(left == right, "По оставленным полям можно различить операции.")
            print("Для двух разных методов получилась одна запись.")
            return
        check(args.folder or HERE, write, read)
        for field in ("status", "path"):
            require(short(write, {field}) != short(alternative(write), {field}),
                    f"Пропущена подсказка в поле {field}.")
        print("Отрицательный контроль пройден. И статус, и путь по отдельности выдают метод.")
        print("Проверены входные данные. Оцените смысл поручений и ответов самостоятельно.")
    except (OSError, ValueError, RecursionError) as error:
        cli.exit(1, f"Проверка не пройдена. {error}\n")


if __name__ == "__main__":
    main()
