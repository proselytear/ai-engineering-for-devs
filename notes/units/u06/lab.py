"""У06. Из каталога notes запустите python3 units/u06/lab.py --help."""
import argparse
from http.client import HTTPException
import json
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode = True
if sys.version_info < (3, 11):
    sys.exit("Нужен Python 3.11 или новее")
UNIT = Path(__file__).resolve().parent
ROOT = UNIT.parents[1]
WORK = ROOT / ".work" / "u06"
sys.path.insert(0, str(ROOT))

from harness import Hooks, decision, read_spec, run
from gateway import Gateway
from inference import EXAMPLE, MAIN, MODELS, OUTPUT, SERVER, SPARE, WINDOW, Transport, digest

FIXED = (MAIN,)
FLEX = MODELS


def check(ok, message):
    if not ok:
        raise ValueError(message)


def valid(sample, name, key):
    return (sample["server"] == SERVER and sample["requested"] == sample["reported"] == name
            and sample["catalog_digest"] == sample["loaded_digest"]
            and sample["prompt_sha256"] == key and sample["loaded_ctx"] == WINDOW
            and 0 < sample["prompt_tokens"] <= WINDOW - OUTPUT
            and 0 < sample["output_tokens"] <= OUTPUT and sample["client_ms"] > 0
            and bool(sample["answer"].strip()))


def packet(work):
    data = json.loads((UNIT / "measurements.json").read_text(encoding="utf-8"))
    samples = data["samples"]
    check((data["ctx"], data["max_output"], data["server"]) == (WINDOW, OUTPUT, SERVER),
          "Изменились условия замера")
    check(decision("B")["spec_rev"] == "B1", "Нужен снимок М18 с принятой B1")
    documents = []
    sends = []

    def read(rev):
        documents.append(rev)
        return read_spec(rev)

    def replay(req):
        sends.append(digest(req["text"]))
        return samples[MAIN]["answer"]

    hooks = Hooks(read=read, retrieve=lambda req: EXAMPLE, model=replay)
    good = run("B", profile="measurement", hooks=hooks, work=work)
    bad = run("B", profile="measurement", proposals=["B2"], hooks=hooks, work=work)
    check(good["status"] == "ok" and bad["status"] == "denied" and bad["reason"] == "wrong_revision"
          and documents == ["B1"] and len(sends) == 1, "Не разделены B1 и B2 или изменён вход")
    print("Офлайн. Harness прочитал B1. B2 остановлена до чтения. Новых HTTP-вызовов нет.")
    for name in MODELS:
        sample = samples[name]
        check(valid(sample, name, sends[0]), f"Вход отличается от замера {name}. Сверьте harness/measurement.md, B1 и вопрос. Оставьте свой review.md без изменений.")
        print(f"Замер {name}: вход {sample['prompt_tokens']} + резерв {OUTPUT} из {WINDOW}, "
              f"получено {sample['output_tokens']}, {sample['client_ms']} мс, {sample['done_reason']}")
    false_receipt = dict(samples[MAIN], reported=SPARE)
    check(not valid(false_receipt, MAIN, sends[0]), "Подмена модели осталась незамеченной")
    check(not valid(dict(samples[MAIN], prompt_sha256="wrong"), MAIN, sends[0]),
          "Принята запись для другого запроса")
    check(samples[MAIN]["catalog_digest"] != samples[SPARE]["catalog_digest"], "Одна версия")
    print("Подменённое имя в копии ответа обнаружено. Качество объяснения оцените по B1.")
    return samples


class CheckedCopy:
    """Учебный источник сверенной записи для опыта с повторной выдачей."""
    reviewed = True
    live = ()

    def __init__(self):
        self.attempts = []

    def send(self, model, text, run_id):
        self.attempts.append((run_id, model))
        return "B1. Без q все записи, пустой q даёт 400. Учитываем регистр title. java: [2], Java: [1, 3]."


def probe(gate, session, profile, expected, model=None, *, cache=False):
    row, answer = gate.request(session, profile, cache=cache)
    mode = "HTTP" if gate.transport.live else ("учебный ответ" if cache else "запись")
    print(f"{row['team']:4} {row['outcome']:12} {row['model'] or '-':18} "
          f"чтений={row['reads']} sends={row['sends']} попыток={row['attempts']} ({mode})")
    ok = expected in ("hit", "reply")
    check(row["outcome"] == expected and row["model"] == model,
          f"{row['team']}: ожидали {expected}, маршрут {model}, проверьте правило")
    check(row["status"] == ("ok" if ok else "denied") and bool(answer) == ok,
          "Отказ и полученный ответ смешаны")
    check(row["reads"] == int(expected != "access") and row["sends"] == int(ok)
          and row["attempts"] == int(expected == "reply"), "Проверьте фактические вызовы")
    if expected == "reply":
        check(gate.transport.attempts[-1] == (row["run_id"], model), "Неверная связь отправки")
        if gate.transport.live:
            receipt = gate.transport.receipts[-1]
            check(receipt["run_id"] == row["run_id"] and receipt["reported"] == model,
                  "Сервер не подтвердил модель")
            print(answer)
    return row


def cache_trial(rules, work, reader, revoked):
    print("Кэш. Независимая проба на проверенном учебном ответе, без HTTP.")
    gate = Gateway(rules, CheckedCopy(), work, 3, MODELS, reader)
    # Новый шлюз при каждой смене ролей. Право отзываем у второго участника.
    a, b = (gate.first, gate.second) if revoked == "blue" else (gate.second, gate.first)
    keeper = gate.accounts[a].team
    print(f"Проверяем доступ {revoked} к записи {keeper}, затем отзыв у {revoked}.")
    first = probe(gate, a, FIXED, "reply", MAIN, cache=True)
    second = probe(gate, b, FIXED, "reply", MAIN, cache=True)
    check(first["entry"] != second["entry"] and gate.open(b, first["entry"]) is None,
          f"{revoked} открывает чужую запись {keeper}")
    for session, original in ((a, first), (b, second)):
        hit = probe(gate, session, FIXED, "hit", MAIN, cache=True)
        check(hit["entry"] == original["entry"] and gate.open(session, hit["entry"]),
              "Запись не открывается владельцу")
    check(gate.used == {"red": 1, "blue": 1}, "Копия израсходовала квоту генерации")
    gate.grants.remove(b)
    probe(gate, b, FIXED, "access", cache=True)
    check(gate.open(b, second["entry"]) is None, f"Старая ссылка {revoked} действует после отзыва")
    try:
        gate.read(b, "B1")
    except PermissionError:
        pass
    else:
        raise ValueError(f"Исполнитель разрешил чтение {revoked} после отзыва")
    probe(gate, a, FIXED, "hit", MAIN, cache=True)
    check(len(gate.transport.attempts) == 2, "После отзыва появилась лишняя отправка")
    print(f"Чужая и отозванная ссылки закрыты. Чтение {revoked} отклонено, {keeper} работает.")


def trial(rules, transport, work, quota, window, reader):
    print(f"Один период, квота {quota} на команду, кэш выключен.")
    gate = Gateway(rules, transport, work, quota, transport.live or MODELS, reader)
    rows = [probe(gate, gate.first, FIXED, "reply", MAIN) for _ in range(quota)]
    rows.append(probe(gate, gate.first, FIXED, "quota", MAIN))
    rows.append(probe(gate, gate.second, FIXED, "reply", MAIN))
    check(gate.used == {"red": quota, "blue": 1}, "Сверьте расход по командам")
    check(len({row["prompt_sha256"] for row in rows}) == 1, "Входы различаются")
    check(len({row["run_id"] for row in rows}) == len(rows), "Запуски смешаны")
    if transport.live == FIXED:
        print("Вторая модель не проверялась по HTTP. Замена не подтверждена.")
        return rows

    # Бюджет входа оценивается по записи для этого запроса, до отправки.
    required = transport.examples[SPARE]["prompt_tokens"] + OUTPUT
    ready = (SPARE,) if rules.fits(required - OUTPUT, OUTPUT, window) is True else ()
    check(bool(ready) == (required <= window), "Сверьте длину входа, резерв и границу окна")
    print(f"Новый период. Основная исключена. Резерв требует {required}, предел {window}.")
    gate = Gateway(rules, transport, work, quota, ready, reader)
    rows.append(probe(gate, gate.first, FIXED, "no_route"))
    if ready:
        rows.append(probe(gate, gate.first, FLEX, "reply", SPARE))
    else:
        rows.append(probe(gate, gate.first, FLEX, "no_route"))
    check(gate.used == ({"red": 1} if ready else {}), "Отказ исчерпал квоту")
    return rows


def exercise(args, samples, work):
    import student
    for allowed, ready, expected in ((FLEX, MODELS[::-1], MAIN), (FLEX, (), None),
                                     ((SPARE,), FIXED, None), (MODELS[::-1], MODELS, SPARE)):
        check(student.select(allowed, ready) == expected, "Сверьте приоритет профиля и доступность")
    for length, reserve, cap, expected in ((104, 24, 128, True), (105, 24, 128, False),
                                            (104, 1, 128, True)):
        check(student.fits(length, reserve, cap) is expected, "Проверьте границу вместимости из У02")
    for team in ("red", "blue"):
        counts = {"red": 1, "blue": 2}
        check(student.admit(team, counts, 2) is (team == "red"),
              "Проверьте, по чьим отправкам исчерпана квота")
    keys = [student.partition(*item) for item in (
        ("red", "B1", MAIN, "x"), ("blue", "B1", MAIN, "x"), ("red", "B1", SPARE, "x"),
        ("red", "B1", MAIN, "y"), ("red", "other", MAIN, "x"))]
    check(len(set(keys)) == len(keys), "Ключ кэша смешивает условия")
    reader = read_spec
    if args.mcp:
        from units.m09.adapter import read as reader
    print("Чтение в опытах шлюза:", "MCP, дочерний процесс" if args.mcp else "файл в процессе Harness")
    for revoked in ("blue", "red"):
        cache_trial(student, work, reader, revoked)
    rows = trial(student, Transport(samples), work, args.quota, args.window, reader)
    print("Проверены решения шлюза. Воспроизведение не подтверждает вызов Ollama.")
    receipts = []
    if args.live:
        transport = Transport(samples, FIXED if args.live == "main" else MODELS)
        rows = trial(student, transport, work, args.quota, args.window, reader)
        receipts = [{k: v for k, v in r.items() if k != "answer"} for r in transport.receipts]
        print(f"Подтверждённых ответов HTTP: {len(receipts)}. Оцените содержание отдельно.")
    if args.save:
        path = WORK / f"trace-{rows[0]['run_id']}.json"
        data = dict(mode=args.live or "replay", backup_cap=args.window, reader="mcp" if args.mcp else "file",
                    rules=digest((UNIT / "student.py").read_text(encoding="utf-8")),
                    rows=rows, receipts=receipts)
        with path.open("x", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False, indent=2)
        if args.quota == 1:
            print("Этой квоты хватит на одну теневую копию. Для двух выполните "
                  "python3 units/u06/lab.py --student --quota 2 --save")
        print(f"Запись для У07: {path.relative_to(ROOT)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--student", action="store_true", help="проверить student.py")
    parser.add_argument("--mcp", action="store_true", help="читать через локальный сервер М09")
    parser.add_argument("--quota", type=int, choices=(1, 2), default=1, help="попыток на команду")
    parser.add_argument("--window", type=int, default=WINDOW,
                        help="учебный предел для резервного маршрута")
    parser.add_argument("--live", choices=("main", "both"), help="явно включить локальную Ollama")
    parser.add_argument("--save", action="store_true", help="сохранить метаданные опыта")
    args = parser.parse_args()
    if not 1 <= args.window <= WINDOW:
        parser.error(f"Укажите целый предел от 1 до {WINDOW}")
    if not args.student and (args.live or args.save or args.mcp or args.quota != 1 or args.window != WINDOW):
        parser.error("Для изменения опыта укажите --student")
    if args.live and (args.window != WINDOW or args.quota != 1):
        parser.error("Изменение квоты и окна доступно только без сети")
    WORK.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK) as temp:
        work = Path(temp)
        samples = packet(work)
        if args.student:
            exercise(args, samples, work)
        else:
            print("Теперь заполните units/u06/student.py и запустите с --student.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, HTTPException, ValueError, RuntimeError, TypeError, KeyError, SyntaxError,
            ImportError, AttributeError, IndexError, NameError, ArithmeticError, AssertionError) as error:
        print("Проверка остановлена:", error, file=sys.stderr)
        sys.exit(2)
