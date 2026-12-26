"""У02. Данные и проверка B1. В этом файле нет сетевого клиента."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import sys

if sys.version_info < (3, 11):
    sys.exit("Нужен Python 3.11 или новее. Проверьте python3 --version.")
sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from harness import Hooks, decision, read_spec, run, spec_path

WORK = Path(".work/u02")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


DATA = read(HERE / "inputs.json")


def reference(q):
    require(isinstance(q, str) and q, "Нужна непустая подстрока q.")
    return [note["id"] for note in DATA["notes"] if q in note["title"]]


def valid(task, q, answer):
    ids = reference(q)
    if task == "label":
        return answer.strip() == ("Y" if 1 in ids else "N")
    require(task == "ids", "Неизвестный вид задания.")
    try:
        values = json.loads(answer)
    except ValueError:
        return False
    return (type(values) is list and all(type(i) is int for i in values)
            and values == ids)


def prompt(task, q, size, template):
    """Фиксированная задача по B1. Удлинение меняет только исключённое из поиска поле."""
    notes = [dict(n) for n in DATA["notes"]]
    if size == "long":
        notes[0]["body"] += DATA["padding"] * DATA["repetitions"]
    question = "Return a JSON array of matching integer ids in ascending order."
    text = ("B1: match if title contains q. Case sensitive. Ignore body.\n"
            + "q=" + json.dumps(q) + "\n"
            + json.dumps(notes, separators=(",", ":")) + "\n" + question)
    if task == "label":
        extra = "body=" + notes[0]["body"] + ". " if size == "long" else ""
        text = ("B1. Include the note if title contains q. Match case. "
                + extra + f"title=Java, q={q}. Reply Y for include or N for exclude. Answer:")
    if template == "plain":
        return text if task == "label" else text + "\nAnswer:"
    return "<|im_start|>user\n" + text + "<|im_end|>\n<|im_start|>assistant\n"


def baseline(length, reserve, cap):
    return length + reserve <= cap


def load_rule(work, student):
    if not student:
        return baseline
    path = work / "rule.py"
    require(path.is_file(), "Сначала создайте свою копию rule.py в рабочем каталоге.")
    fn = runpy.run_path(str(path)).get("fits")
    require(callable(fn), "Не найдена функция fits.")
    return fn


def check_rule(fn):
    for length, reserve, cap in [(104, 24, 128), (104, 24, 127), (12, 1, 15),
                                 (12, 1, 12), (127, 2, 128), (1100, 7, 1200)]:
        require(fn(length, reserve, cap) is baseline(length, reserve, cap),
                f"Проверьте fits при входе {length}, резерве {reserve} и пределе {cap}.")


def b1():
    approved = decision("B")
    require(approved["spec_rev"] == DATA["revision"] == "B1", "Восстановите согласованный B1.")
    data = read_spec("B1").encode("utf-8")
    require(hashlib.sha256(data).hexdigest() == approved["sha256"],
            "Текст B1 расходится с принятой редакцией.")


def dispatch(work, name, text, length, reserve, cap, fits, generate):
    """Единственный путь в модель. В адаптер передаём выделенное поручение B1."""
    def policy(req):
        if req["recipient"] != "local" or req["spec_rev"] != "B1":
            return False
        if req["action"] == "read":
            return True
        return (req["action"] == "send" and text in req["text"]
                and fits(length, reserve, cap) is True
                and baseline(length, reserve, cap))

    hooks = Hooks(policy=policy, retrieve=lambda _: text, model=lambda _: generate())
    return run("B", hooks=hooks, task_id=name, proposals=["B1"], work=work)


def verify_dispatch(work, fits):
    calls = []

    def receiver():
        calls.append(True)
        return "[1,3]"

    for cap, expected in ((128, 1), (127, 0)):
        calls.clear()
        record = dispatch(work, "u02-guard", prompt("ids", "av", "short", "plain"),
                          104, 24, cap, fits, receiver)
        status = "ok" if expected else "denied"
        require(record["status"] == status and record["sends"] == expected == len(calls),
                f"Проверьте остановку до отправки при лимите {cap}.")
        print(f"Учебный счётчик. Лимит {cap}, статус {status}, вызовов {len(calls)}.")


def offline():
    b1()
    check_rule(baseline)
    require(reference("av") == [1, 3] and reference("Av") == [2], "Проверьте данные B1.")
    require(valid("label", "av", "Y") and valid("label", "Av", "N")
            and not valid("label", "Av", "Y"), "Ошибка контроля метки.")
    fixture = DATA["fixture"]
    require(fixture["input"] + DATA["reserve"]["ids"] == fixture["cap"], "Проверьте границу примера.")
    for row in fixture["responses"]:
        ok = (valid("ids", row["q"], row["answer"])
              and row["total_ms"] <= fixture["deadline_ms"]
              and row["peak_mib"] <= fixture["budget_mib"])
        require(row["pass"] is ok, "Решение разошлось с контрольными данными.")
    for extra in ("[1,1,3]", "[3,1]", "[true,3]", "[1,3,4]", "[1,3] текст"):
        require(not valid("ids", "av", extra), "Ложный допуск списка.")
    print("B1. Метки, списки, время и RAM проверены на учебных данных.")
    print("Контроль границы 104 + 24. При 128 помещается, при 127 нет. Инференс не запускался.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, default=WORK)
    parser.add_argument("--student", action="store_true")
    parser.add_argument("--q")
    parser.add_argument("--ids")
    parser.add_argument("--show", action="store_true")
    args = parser.parse_args()
    offline()
    if args.student:
        fn = load_rule(args.work, True)
        check_rule(fn)
        verify_dispatch(args.work, fn)
    if args.show:
        for task in ("label", "ids"):
            print(prompt(task, "av", "short", "plain"))
    if args.q is not None or args.ids is not None:
        require(args.q is not None and args.ids is not None, "Вместе укажите --q и --ids.")
        require(valid("ids", args.q, args.ids),
                "Список не совпал с B1. Проверьте регистр, поле, полноту и порядок id.")
        print("Список совпал с B1.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, NotImplementedError, SyntaxError) as exc:
        sys.exit(f"Проверка остановлена. {exc}")
