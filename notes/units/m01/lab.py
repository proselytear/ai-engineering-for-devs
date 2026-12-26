"""Проверка двух сообщений и выдержки из записи S. Без обращения к модели."""

import argparse
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "intro" / "observation.json"
QUESTION = (
    "Что известно об исходе этого запроса к локальному приложению для заметок? "
    "Можно ли установить точное значение поля title при чтении этой же заметки? "
    "Кратко обоснуй каждый вывод."
)
MATCH = "подтверждено сообщением"
GUESS = "совпало с записью S из введения, но в сообщении нет подтверждения"
ERROR = "противоречит записи из введения"


def require(condition, why):
    if not condition:
        raise ValueError(why)


def read(path):
    return path.read_text(encoding="utf-8-sig").rstrip("\n")


def unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        require(key not in fields, f"Поле {key!r} повторяется. Сверьте блок с записью из введения.")
        fields[key] = value
    return fields


def decode(text):
    return json.loads(text, object_pairs_hook=unique_fields)


def same_data(left, right):
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def observation():
    source = decode(read(SOURCE))
    expected = {"request": {"title": "  ", "body": "draft"}, "status": 201,
                "get": {"id": 1, "title": "  ", "body": "draft"}}
    require(isinstance(source, dict) and all(
        same_data(source.get(k), v) for k, v in expected.items()
    ), "Сверьте observation.json с попыткой S из введения, включая два пробела в title.")
    return source


def evidence(message, source):
    """Что видно в точной копии вопроса, дополненной нулём, одним или двумя ответами."""
    blocks = message.split("\n\n")
    require(len(blocks) in (2, 3, 4) and blocks[0] == QUESTION,
            "Сохраните исходный вопрос и пустые строки между блоками.")
    method, _, body = blocks[1].partition("\n")
    require(method == "POST /notes" and same_data(decode(body), source["request"]),
            "Изменился исходный POST. Сверьте тело, включая пробелы.")
    if len(blocks) == 2:
        return None, None

    # Это тело ответа POST из запуска S во введении. Не подменяем его последующим GET.
    header, _, response = blocks[2].partition("\n")
    code, _, data = response.partition(" ")
    post = decode(data)
    require(header == "Ответ на POST" and code == str(source["status"])
            and same_data(post, {"id": 1, "title": "  ", "body": "draft"}),
            "Сверьте блок ответа POST с той же попыткой S из введения.")
    status = int(code)
    if len(blocks) == 3:
        return status, None

    note_id = post["id"]
    path, _, result = blocks[3].partition("\n")
    require(path == f"GET /notes/{note_id}", "У GET должен быть id из ответа POST.")
    code, _, data = result.partition(" ")
    note = decode(data)
    require(code == "200" and same_data(note, source["get"]) and note["id"] == note_id,
            "Ответ GET отличается от записи S из введения. Проверьте статус, id, title и body.")
    return status, note["title"]


def judge(claim, observed, visible):
    if claim != observed:
        return ERROR
    return MATCH if claim == visible else GUESS


def check_pair(source):
    first = read(HERE / "first.txt")
    second = read(HERE / "second.txt")
    require(second.startswith(first + "\n\nОтвет на POST\n"),
            "Во второй копии должен добавиться только результат попытки.")
    before = evidence(first, source)
    after = evidence(second, source)
    require(before == (None, None), "В первом сообщении уже есть результат.")
    require(after == (201, "  "), "Нужны оба ответа из введения, включая GET.")
    title = source["get"]["title"]
    require(judge("  ", title, before[1]) == GUESS
            and judge("  ", title, after[1]) == MATCH
            and all(judge(x, title, after[1]) == ERROR for x in (" ", "")),
            "Не удалось различить догадку, подтверждение и ошибку.")
    return before, after


def report(label, source, seen):
    status, title = seen
    print(label)
    print("  POST 201:", judge(201, source["status"], status))
    print("  При чтении два пробела:", judge("  ", source["get"]["title"], title))
    if title is not None:
        print(f"  GET вернул title = {json.dumps(title)}, длина {len(title)}.")
        print("  Версия про один пробел:", judge(" ", source["get"]["title"], title))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", type=Path, help="Копия сообщения с целыми блоками из введения")
    args = parser.parse_args()
    try:
        source = observation()
        first, second = check_pair(source)
        print("Проверяем предположения о статусе 201 и двух пробелах по тексту сообщений.")
        print("Ответы модели программа не читает.")
        if args.check is not None:
            report("Ваша выдержка", source, evidence(read(args.check), source))
        else:
            report("first.txt", source, first)
            report("second.txt", source, second)
    except json.JSONDecodeError:
        parser.exit(2, "Проверьте тела JSON и разделение блоков пустой строкой.\n")
    except (OSError, ValueError, RecursionError) as error:
        parser.exit(2, f"Проверка остановлена. {error}\n")


if __name__ == "__main__":
    main()
