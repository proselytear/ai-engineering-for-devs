"""Сопоставление записей Notes. При запуске не нужен ни сервер, ни доступ к LLM."""

import argparse
import json
from pathlib import Path
import re
import sys


HERE = Path(__file__).resolve().parent
START_CONTROLLER = "53f546c2e7fd03790a163bb50a13e1bdd46d83729750975a1afdea2a26e11dc7"
LABELS = {
    "same": "заголовок совпал с отправленным",
    "changed": "прочитан другой заголовок",
    "unknown": "чтение не подтверждает результат этого POST",
}


def load(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def compare(post, read):
    """Первым делом устанавливаем связь операций, потом сравниваем текст."""
    if post["run"] != read["run"]:
        return "unknown", "POST и GET относятся к разным запускам"
    if post["status"] != 201 or read["status"] != 200:
        return "unknown", "нет пары успешных операций создания и чтения"
    note_id = post["response"]["id"]
    received = read["response"]
    if read["path"] != f"/notes/{note_id}" or received["id"] != note_id:
        return "unknown", "путь GET или полученный id не совпадает с id из POST"
    title = received["title"]
    if title == post["request"]["title"]:
        return "same", f"GET вернул {title!r}, длина {len(title)}"
    return "changed", f"GET вернул {title!r}, длина {len(title)}"


def check_sources():
    data = load("exchanges.json")
    require(data["snapshot"] == "START" and data["controller_sha256"] == START_CONTROLLER,
            "В записи изменено обозначение исходной версии Notes.")
    cases = data["cases"]
    for run, title in (("S", "  "), ("N", "Plan")):
        post, read = cases[run]["post"], cases[run]["get"]
        pair = f"Запуск {run}. "
        request = {"title": title, "body": "draft"}
        note = {"id": 1, **request}
        require(post["run"] == read["run"] == run, pair + "Сверьте метки POST и GET.")
        require(post["request"] == request, pair + "Проверьте оба поля запроса, включая пробелы.")
        for event, status in ((post, 201), (read, 200)):
            require(type(event["status"]) is int and event["status"] == status,
                    pair + f"Ожидался статус {status}.")
            result = event["response"]
            require(type(result["id"]) is int and result == note,
                    pair + f"Изменились поля ответа для статуса {status}.")
        require(compare(post, read)[0] == "same", pair + "Чтение не связано с созданием.")

    post, read = cases["S"]["post"], cases["S"]["get"]
    prompt = (HERE / "prompt.txt").read_text(encoding="utf-8-sig")
    bodies = [line for line in prompt.splitlines() if line.lstrip().startswith("{")]
    require(re.search(r"(?<!\S)POST /notes(?!\S)", prompt) and len(bodies) == 1,
            "В prompt.txt нужен один запрос POST /notes с телом JSON на отдельной строке.")
    try:
        submitted = json.loads(bodies[0])
    except json.JSONDecodeError as error:
        raise ValueError("В prompt.txt повреждена строка JSON.") from error
    require(submitted == post["request"],
            "В prompt.txt тело POST отличается от запуска S. Сверьте title и body, включая пробелы.")

    expected = {"request": post["request"], "status": post["status"], "get": read["response"]}
    observed = load("observation.json")
    require(observed == expected and type(observed["get"]["id"]) is int
            and type(observed["status"]) is int,
            "В observation.json должна быть точная краткая запись запуска S.")
    require(compare(post, cases["N"]["get"])[0] == "unknown",
            "Чужой GET ошибочно принят за результат этого POST.")
    return cases


def describe(verdict):
    key, reason = verdict
    return f"{key} ({LABELS[key]}). {reason}."


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--use-get", choices=("S", "N"), help="Чей GET сопоставить с POST из S")
    parser.add_argument("--get-title", help="Заменить title в копии ответа GET в памяти")
    parser.add_argument("--predict", choices=tuple(LABELS), help="Ваш прогноз для этой пары")
    args = parser.parse_args()
    try:
        cases = check_sources()
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as error:
        print(f"Проверьте исходные записи в units/intro. {error}", file=sys.stderr)
        return 2

    post = cases["S"]["post"]
    if args.use_get is None and args.get_title is None and args.predict is None:
        for run, case in cases.items():
            print(f"{run}.", describe(compare(case["post"], case["get"])))
        print("POST из S и GET из N.", describe(compare(post, cases["N"]["get"])))
        print("Краткая запись S совпала с observation.json.")
        return 0

    read = cases[args.use_get or "S"]["get"]
    if args.get_title is not None:
        read = {**read, "response": {**read["response"], "title": args.get_title}}
        print("Условный опыт. Изменена копия ответа GET в памяти.")
    verdict = compare(post, read)
    print(f"POST из S и GET из {read['run']}.", describe(verdict), flush=True)
    if args.predict is not None and args.predict != verdict[0]:
        print("Прогноз расходится с данными. Сверьте запуск, id и символы в title.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
