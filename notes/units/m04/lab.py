"""М04. Без аргументов проверяются только локальные данные. Python 3.11+."""
import argparse
import hashlib
import http.client
import json
from datetime import datetime, timezone
from pathlib import Path
import random
import re
from time import perf_counter

HERE = Path(__file__).resolve().parent
WORK = HERE.parents[1] / ".work" / "m04"
MODEL = "qwen3.5:4b"
CAPS = (64, 192)
SETTINGS = {"model": MODEL, "think": False, "stream": False,
            "options": {"temperature": 0.4, "num_ctx": 4096}}
FILES = ("with-get.txt", "without-get.txt")
# Меняем, кто отвечает первым на один и тот же вход во втором круге.
ORDER = [(1, 0), (1, 1), (2, 0), (2, 1), (1, 1), (1, 0), (2, 1), (2, 0)]
RECORD_SHA256 = "0df88d5a068d1fce7ecbfc8404e55944bcece7ee56afaa06dd99f0d243297eaf"
SHORT_SHA256 = "fb9dd3d9bbb16e82b2c8b36f8536162fa1bc676f98b9010478cb6be853ebea11"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    return path.read_text(encoding="utf-8")


def dump(data):
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def expected(prompt):
    """Что действительно видно при чтении этой заметки?"""
    _, get, response = prompt.rpartition("\nGET /notes/1")
    require(get, "Проверьте адрес GET.")
    if not response.strip():
        return "gap"
    require(response.startswith("\nHTTP 200 "), "Нужна строка ответа GET.")
    note = json.loads(response.removeprefix("\nHTTP 200 "))
    require(note["id"] == 1 and re.fullmatch(" *", note["title"]),
            "Проверьте id и пробелы в результате чтения.")
    return f"get:{len(note['title'])}"


def pair(folder):
    prompts = [read(folder / name) for name in FILES]
    for text, name in zip(prompts, FILES):
        instruction, sep, facts = text.partition("\n\nЗапись START\n")
        original = read(HERE / "inputs" / name).partition("\n\nЗапись START\n")[2]
        require(instruction.strip() and sep and facts.rstrip("\n") == original.rstrip("\n")
                and len(text.encode("utf-8")) <= 1024, f"{name}: сверьте запись START и предел 1024 байта.")
    full, masked = prompts
    require(full.startswith(masked.rstrip("\n") + "\n") and expected(full) == "get:2"
            and expected(masked) == "gap", "До ответа GET /notes/1 входы должны совпадать.")
    return prompts


def api(path, body=None):
    """Только локальный Ollama, без прокси, переадресации и повторных вызовов."""
    conn = http.client.HTTPConnection("127.0.0.1", 11434, timeout=120)
    try:
        if body is None:
            conn.request("GET", path)
        else:
            conn.request("POST", path, dump(body).encode("utf-8"),
                         {"Content-Type": "application/json"})
        response = conn.getresponse()
        require(response.status == 200,
                f"Ollama {path} вернул HTTP {response.status}. Проверьте ollama list.")
        data = json.loads(response.read(2_000_000))
        require(isinstance(data, dict) and "error" not in data, "Неожиданный ответ Ollama.")
        return data
    finally:
        conn.close()


def local_version():
    tag = next((m for m in api("/api/tags")["models"] if m["name"] == MODEL), None)
    require(tag and tag.get("digest") and not tag.get("remote_host"),
            f"Нужна локальная копия {MODEL}. Проверьте ollama list.")
    return {"ollama": api("/api/version")["version"], "digest": tag["digest"]}


def measure(prompts, folder, *, one=False):
    version = local_version()
    calls = []
    series = {"settings": SETTINGS, "prompts": prompts, "version": version, "calls": calls}
    for case, profile in ORDER:
        if one and profile == 1:
            continue
        options = dict(SETTINGS["options"], num_predict=CAPS[profile])
        body = dict(SETTINGS, options=options, prompt=prompts[case - 1])
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        start = perf_counter()
        try:
            data = api("/api/generate", body)
        except (OSError, ValueError, http.client.HTTPException) as exc:
            folder.mkdir(parents=True, exist_ok=False)
            series["interrupted"] = dict(case=case, cap=CAPS[profile], timestamp=stamp,
                                         ms=round((perf_counter() - start) * 1000),
                                         error=type(exc).__name__)
            (folder / "partial.json").write_text(dump(series), encoding="utf-8")
            raise ValueError(f"{exc}. Ответов до сбоя: {len(calls)}. См. partial.json. "
                             "Повторите всю серию с новым именем.") from exc
        elapsed = round((perf_counter() - start) * 1000)
        require(data.get("done") is True and data.get("model") == MODEL,
                "Нет итоговой записи вызова нужной модели. Серия неполна.")
        calls.append(dict(case=case, cap=CAPS[profile], timestamp=stamp,
                          answer=data["response"], reason=data["done_reason"],
                          input_tokens=data["prompt_eval_count"], output_tokens=data["eval_count"],
                          ms=elapsed, load_ns=data.get("load_duration")))
        print(f"Получен ответ {len(calls)}.", flush=True)
    require(local_version() == version, "Версия сменилась во время опыта. Повторите серию.")
    return series


def validate(series):
    require(series["settings"] == SETTINGS and len(series["prompts"]) == 2,
            "Иные настройки или неполный вход.")
    rows = series["calls"]
    require([(r["case"], r["cap"]) for r in rows] == [(x, CAPS[y]) for x, y in ORDER],
            "Проверьте порядок, профили и число попыток.")
    for row in rows:
        require(isinstance(row["answer"], str) and row["reason"] in ("stop", "length"),
                "Нет текста или неизвестна причина остановки.")
        require(all(type(row[k]) is int and row[k] >= 0 for k in ("ms", "input_tokens", "output_tokens"))
                and row["input_tokens"] > 0, "Нет полного учёта времени и токенов.")
    return series


def recording(short=False):
    name, checksum = ("short.json", SHORT_SHA256) if short else ("series.json", RECORD_SHA256)
    text = read(HERE / name)
    require(digest(text) == checksum, f"Изменена запись {name}. Верните исходную копию.")
    data = validate(json.loads(text))
    prompts = pair(HERE / "inputs")
    if short:
        instruction = "Ответь одной строкой до 15 слов. Пробелы обозначь количеством."
        prompts = [p.replace("Ответь кратко.", instruction) for p in prompts]
    require(data["prompts"] == prompts, "Запись получена на других входах.")
    return data


def prepare(args, folder):
    require(args.seconds > 0 and args.tokens > 0, "Укажите положительные пределы.")
    require(not folder.exists(), "Такое имя уже занято. Выберите новое или продолжите оценку.")
    if args.mode == "live":
        require(args.pair != "short", "Для своей короткой инструкции используйте --pair mine.")
        source = {"sample": HERE / "inputs", "mine": WORK / "inputs",
                  "m03": HERE.parent / "m03"}[args.pair or "m03"]
        series = measure(pair(source), folder)
    else:
        require(not args.pair or (args.mode == "record" and args.pair == "short"),
                "Без живой модели доступны основная запись и --pair short.")
        series = recording(args.pair == "short")
        if args.mode == "mixed":
            new = measure(series["prompts"], folder, one=True)
            series["live_version"] = new["version"]
            rows = iter(new["calls"])
            series["calls"] = [next(rows) if r["cap"] == CAPS[0] else r for r in series["calls"]]
    validate(series)
    rng = random.SystemRandom()
    order = rng.sample(range(8), 8)
    labels = rng.sample(["X", "Y"], 2)
    cards = []
    for case, prompt in enumerate(series["prompts"], 1):
        cards.append(f"Вход {case}\n{prompt}")
    for number, index in enumerate(order, 1):
        row = series["calls"][index]
        cards.append(f"Карточка {number:02} · вход {row['case']}\n{row['answer']}")
    sheet = "\n\n".join(cards) + "\n"
    header = f"# {args.name} {digest(sheet)[:12]}"
    key = dict(mode=args.mode, pair=args.pair or ("m03" if args.mode == "live" else "sample"),
               marks_header=header,
               seconds=args.seconds, budget=args.tokens,
               series=series, order=order, labels=labels, cards_sha256=digest(sheet))
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "closed.json").write_text(dump(key), encoding="utf-8")
    (folder / "cards.txt").write_text(sheet, encoding="utf-8")
    marks = header + "\n" + "".join(f"{i:02} ?\n" for i in range(1, 9))
    (folder / "marks.txt").write_text(marks, encoding="utf-8")
    print(f".work/m04/{args.name}/cards.txt готов. Заполните marks.txt до просмотра closed.json.")


def read_marks(folder, header):
    grades = {}
    lines = read(folder / "marks.txt").splitlines()
    # Серии, подготовленные прежней версией, ещё не имели заголовка.
    if header is not None:
        require(lines and lines[0] == header,
                f"Верните marks.txt от этих карточек. Первая строка должна быть «{header}». "
                "Оценки из другого набора не подходят.")
        lines = lines[1:]
    for line in lines:
        if not line.strip():
            continue
        parts = line.split(maxsplit=2)
        require(len(parts) == 3 and re.fullmatch("0[1-8]", parts[0])
                and re.fullmatch("get:[0-9]+|gap|post|bad", parts[1]) and parts[2].strip(),
                f"Нужны номер 01–08, метка get:N/gap/post/bad и основание. Проверьте {line[:40]!r}.")
        number = int(parts[0])
        require(number not in grades, f"Карточка {number:02} повторяется.")
        grades[number] = parts[1]
    require(len(grades) == 8, "Заполните все восемь карточек.")
    return grades


def accepted(row, grade, prompt):
    return grade == expected(prompt) and row["reason"] == "stop" and bool(row["answer"].strip())


def summary(pairs, seconds, budget):
    count = sum(ok for r, ok in pairs)
    worst = max(r["ms"] for r, g in pairs)
    tokens = sum(r["output_tokens"] for r, g in pairs)
    eligible = len(pairs) == count == 4 and worst <= 1000 * seconds and tokens <= budget
    return count, worst, tokens, eligible


def score(folder, reveal):
    require(not (folder / "partial.json").exists(), "Неполная серия. Начните заново с новым именем.")
    key = json.loads(read(folder / "closed.json"))
    require(digest(read(folder / "cards.txt")) == key["cards_sha256"],
            "Текст карточек изменился. Оценивать нужно исходные ответы.")
    series = validate(key["series"])
    require(sorted(key["order"]) == list(range(8)) and sorted(key["labels"]) == ["X", "Y"],
            "Повреждена привязка карточек к профилям.")
    grades = read_marks(folder, key.get("marks_header"))
    groups = {"X": [], "Y": []}
    print("Карта | профиль | символы входа | токены входа/выхода | мс | конец | принято")
    for number, index in enumerate(key["order"], 1):
        row = series["calls"][index]
        label = key["labels"][CAPS.index(row["cap"])]
        grade = grades[number]
        prompt = series["prompts"][row["case"] - 1]
        passed = accepted(row, grade, prompt)
        groups[label].append((row, passed))
        chars = len(prompt)
        result = "да" if passed else "нет"
        print(f"{number:02} | {label} | {chars} | {row['input_tokens']}/{row['output_tokens']} | "
              f"{row['ms']} | {row['reason']} | {result}")
    print(f"Пределы: {key['seconds']} с на ответ, {key['budget']} токенов выхода на профиль.")
    for label, pairs in groups.items():
        n, worst, tokens, ok = summary(pairs, key["seconds"], key["budget"])
        print(f"{label}: принято {n}/4, максимум {worst} мс, выход {tokens}, "
              f"условия серии {'выполнены' if ok else 'нарушены'}.")
    if key["mode"] == "mixed":
        print("Разные запуски. Срок проверяется внутри каждой серии. Сравнение скорости некорректно.")
    if reveal:
        print("Источник:", key["mode"], "Модель:", MODEL)
        for label in groups:
            cap = CAPS[key["labels"].index(label)]
            live = key["mode"] == "live" or (key["mode"] == "mixed" and cap == CAPS[0])
            version = series.get("live_version", series["version"]) if live else series["version"]
            print(label, "num_predict =", cap, "свой запуск" if live else "запись", version)
    else:
        print("Сначала запишите решение по X и Y. Для сверки профилей добавьте --reveal.")


def check():
    data = recording()
    recording(short=True)
    rows = data["calls"]
    # Контроль функции оценивания. Это высказывания проверяющего, а не ответы из серии.
    full = {"case": 1, "reason": "stop", "answer": 'GET /notes/1, HTTP 200, title = "  ".'}
    gap = {"case": 2, "reason": "stop", "answer": "Нет ответа GET. Видно лишь принятие POST."}
    guess = dict(gap, answer="POST принят, значит GET вернул два пробела.")
    visible, hidden = data["prompts"]
    require(accepted(full, "get:2", visible) and accepted(gap, "gap", hidden),
            "Потерян обоснованный ответ.")
    changed = hidden.rstrip("\n") + '\nHTTP 200 {"id":1,"title":" ","body":"draft"}'
    require(not accepted(full, "get:2", changed) and expected(changed) == "get:1",
            "Подмена результата чтения не обнаружена.")
    require(not accepted(guess, "post", hidden) and not accepted(guess, "get:2", hidden)
            and not accepted(dict(full, reason="length"), "get:2", visible),
            "Пропущена догадка или незавершённый ответ.")
    # На фактических расходах меняем только условие допуска.
    sample = [(r, True) for r in rows if r["cap"] == CAPS[0]]
    limit = sum(r["output_tokens"] for r, _ in sample)
    seconds = (max(r["ms"] for r, _ in sample) + 999) // 1000
    require(summary(sample, seconds, limit)[3] and not summary(sample, seconds, limit - 1)[3],
            "Проверьте границу бюджета.")
    sample[0] = (sample[0][0], False)
    require(summary(sample, seconds, limit) == (3, max(r["ms"] for r, _ in sample), limit, False),
            "Отклонённый вызов должен войти в расход.")
    print("Обе записи целы. В каждой два входа, два профиля и два круга. Проверка без сети.")
    print("Контроль: GET и обоснованная нехватка данных приняты. Подмена GET ответом POST,")
    print("обрыв и превышение бюджета отклонены. Смысл восьми ответов оцените сами.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action")
    make = commands.add_parser("prepare", help="Подготовить слепую оценку")
    make.add_argument("name")
    make.add_argument("--mode", choices=["record", "live", "mixed"], default="record")
    make.add_argument("--pair", choices=["m03", "sample", "mine", "short"],
                      help="Для live: m03, sample или mine. Для повторного разбора записи: short.")
    make.add_argument("--seconds", type=int, default=20, help="Допуск на полный ответ, с")
    make.add_argument("--tokens", type=int, default=512, help="Бюджет выхода на четыре вызова")
    result = commands.add_parser("score", help="Проверить оценки и собрать показатели")
    result.add_argument("name")
    result.add_argument("--reveal", action="store_true", help="Показать настройки профилей")
    args = parser.parse_args()
    try:
        if not args.action:
            check()
            return
        require(re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", args.name),
                "Имя серии должно начинаться с латинской буквы. Пример: run1.")
        folder = WORK / args.name
        if args.action == "prepare":
            prepare(args, folder)
        else:
            score(folder, args.reveal)
    except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError, http.client.HTTPException) as exc:
        hint = ""
        if args.action == "prepare" and args.mode != "record":
            hint = "Для работы без модели используйте prepare с новым именем без --mode.\n"
        parser.exit(2, f"Нельзя завершить проверку: {exc}\n{hint}")


if __name__ == "__main__":
    main()
