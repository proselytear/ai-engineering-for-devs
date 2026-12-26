"""Перенос проверенного приёма в новую сессию. Из notes: python3 units/m15/lab.py"""
import argparse
from copy import deepcopy
from itertools import product
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
WORK = ROOT / ".work" / "m15"
sys.path.insert(0, str(ROOT))

from harness import Hooks, read_spec, run
from units.m14.adapter import search
from units.m15 import adapter
from units.m15.starter import CASES


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def check_cases(rows):
    check(len(rows) == 4, "Нужны две пары")
    for pos, (q, title, body, expected) in enumerate(rows, 1):
        check(all(isinstance(x, str) and x.isascii() and x.isalpha() for x in (q, title, body)),
              "Для этого опыта используйте непустые слова из латинских букв")
        check(expected is (q in title), f"Строка {pos}. Сверьте ожидание с B1, поля и регистр")
    a, b, c, d = rows
    check(a[0] == b[0] == c[0] == d[0], "Зафиксируйте q")
    check(a[1].lower() == b[1].lower() and a[2] == b[2] and a[3] != b[3],
          "Первая пара не отличает поиск без учёта регистра")
    check(c[1] == d[1] and c[0].lower() not in c[1].lower()
          and (c[0] in c[2]) != (d[0] in d[2]), "Вторая пара не изолирует совпадение в body")


def check_rule(rule):
    for args in product(("author", "reviewer", "other"), ("shared", "personal", "other"), (True, False)):
        check(rule(*args) is adapter.permit(*args), f"Проверьте решение для {args}")


def inspect(report):
    for part in ("before", "after"):
        for row in report[part]:
            print(f"Recall {part} | {row['document_id']} | {row['id']} | {row['text']}")
    print("Статус прежнего совета", report["revoked"])
    print("Reflect |", report["reflect"])
    print("Основания Reflect |", report["support"] or "нет, обобщение не подтверждено")
    hint = adapter.validated_hint(report)
    check(set(report["support"]) <= {report["after"][0]["id"]}, "Чужой факт в основании Reflect")
    check("PRIVATE-15" not in report["reflect"], "Личный маркер в обобщении")
    # Отдельный отрицательный контроль. Один верный document_id не доказывает тождество.
    for field in ("text", "id"):
        wrong = deepcopy(report)
        wrong["after"][0][field] += "!"
        try:
            adapter.validated_hint(wrong)
        except ValueError:
            continue
        raise ValueError(f"Принята подмена {field}")
    return hint


TASK = ("Предложи две пары проверок GET /notes. "
        "Для каждого примера укажи q, title, body и ожидаемое присутствие в выдаче.")


def retrieve(req):
    context, trace = search(req, "fields")
    check(set(trace["context"]) == {"4.1", "5.1"}, "Сверьте выдачу М14 по полям B1")
    return context


def compare(work, rule, hint, live, show):
    access = adapter.Access()
    lookups = []

    def lookup(bank):
        lookups.append(bank)
        return hint

    recall = adapter.hook(access, lookup, rule)

    def attempt(label, enabled, *, generate=False, rev="B1", stop_at_send=False, fn=recall):
        sent = []
        sources = []
        start = len(lookups)

        def read(revision):
            check(revision == "B1" and not sources, "Лишнее чтение источника")
            sources.append(read_spec(revision))
            return sources[0]

        def policy(req):
            if req["recipient"] != "local":
                return False
            if req["action"] == "read":
                return True
            if req["action"] != "send":
                return False
            if stop_at_send:
                access.active = False
            text = req["text"]
            allowed = adapter.permit(access.actor, access.bank, access.active)
            if hint in text and not allowed:
                return False
            if ("PRIVATE-15" in text or "без учёта регистра" in text
                    or not sources or sources[0] not in text or text.count(hint) != int(enabled)):
                return False
            sent.append(text)
            return True

        probes = []
        def capture(req):
            probes.append(req["text"])
            return "Запрос получен локальным приёмником."

        hooks = Hooks(read=read, policy=policy, retrieve=retrieve, memory=fn, model=None if generate else capture)
        result = run("B", hooks=hooks, work=work, live=generate, task_id="B-write",
                     proposals=[rev], question=TASK)
        reason = "wrong_revision" if rev == "B2" else "send_policy" if stop_at_send else "complete"
        check(result["reason"] == reason, f"{label}: {result['reason']}, ожидалось {reason}")
        check(result["reads"] == len(sources) == int(rev == "B1")
              and result["sends"] == len(sent) == int(reason == "complete"),
              f"{label}: нарушены границы чтения или отправки")
        if not generate:
            check(probes == sent, "Текст на приёмнике отличается от разрешённого")
        if fn is recall:
            check(lookups[start:] == (["shared"] if enabled else []), f"{label}: неверный доступ к снимку")
        print(f"{label} | {reason} | чтений B1 {result['reads']} | обращений к снимку {len(lookups)-start} | отправок {len(sent)}")
        if generate:
            print("Ответ Ollama |", result["answer"])
        return sent[0] if sent else ""

    empty = attempt("Без памяти", False, fn=lambda _: "")
    check(empty.endswith(TASK) and empty.count(TASK) == 1 and "Попадёт ли Java" not in empty,
          "Ожидается только текущее поручение")
    full = attempt("Исполнитель", True)
    check(full.replace(hint, "") == empty, "Входы различаются чем-то кроме приёма")
    print("Разница на входе модели |", hint)
    if show:
        print("Запрос без памяти\n", empty, "\nЗапрос с памятью\n", full)
    access.bank = "personal"
    check(attempt("Личный банк", False) == empty, "Утечка из личного банка")
    access.bank, access.actor = "shared", "reviewer"
    check(attempt("Рецензент", False) == empty, "Утечка рецензенту")
    access.actor = "author"
    attempt("Отзыв перед отправкой", True, stop_at_send=True)
    check(attempt("После отзыва", False) == empty, "Утечка после отзыва")
    access.active = True
    check(attempt("Доступ восстановлен", True) == full, "Изменился исходный снимок")
    attempt("Черновик", False, rev="B2")
    if live:
        check(attempt("Ollama без памяти", False, generate=True, fn=lambda _: "") == empty,
              "Изменился контрольный запрос")
        check(attempt("Ollama с памятью", True, generate=True) == full, "Изменился запрос с приёмом")
    else:
        print("Учебные ответы для разбора без генерации")
        print("Без памяти | Для q=git заголовок Gitops при body=git не подходит.")
        print("С памятью | q=git. При body=docs из gitops и Gitops подходит первый. "
              "При title=tools не подходят ни body=docs, ни body=git.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--init", action="store_true", help="создать только личную заготовку")
    parser.add_argument("--student", action="store_true", help="проверить свою .work/m15/access.py")
    parser.add_argument("--show", action="store_true", help="вывести два полных запроса")
    parser.add_argument("--live-bank", action="store_true", help="новый Hindsight и Reflect через Ollama")
    parser.add_argument("--live-model", action="store_true", help="два ответа Ollama на запросы B1")
    parser.add_argument("--export", action="store_true", help="сохранить только приём в .work/m15/experience.txt")
    args = parser.parse_args()
    check(WORK.resolve() == WORK, "Проверьте путь .work/m15, ссылка недопустима")
    WORK.mkdir(parents=True, exist_ok=True)
    student = WORK / "access.py"
    if args.init:
        check(sum(vars(args).values()) == 1, "Запускайте --init отдельно")
        with student.open("x", encoding="utf-8") as out:
            out.write((HERE / "starter.py").read_text(encoding="utf-8"))
        print("Заполните .work/m15/access.py")
        return
    snapshot = WORK / "experience.txt"
    if args.export:
        check(not snapshot.exists() and not snapshot.is_symlink(),
              "Снимок .work/m15/experience.txt уже есть. Сверьте его и повторите без --export. "
              "Для нового экспорта сначала переименуйте свой прежний файл.")
    rule, rows = adapter.permit, CASES
    if args.student:
        check(student.is_file() and not student.is_symlink(), "Нужна своя .work/m15/access.py")
        local = runpy.run_path(str(student))
        rule, rows = local["permit"], local["CASES"]
    check_cases(rows)
    if args.student:
        for start in (0, 2):
            own = {tuple(r[:3]) for r in rows[start:start + 2]}
            sample = {r[:3] for r in CASES[start:start + 2]}
            check(own != sample, f"Пара {start // 2 + 1} повторяет заготовку. Подберите свои входы.")
    check_rule(rule)
    print("Ожидания по B1 и правило доступа проверены. Фильтр приложения не запускался.")
    print("Новый Hindsight" if args.live_bank else "Учебная модель статусов, без Hindsight")
    hint = inspect(adapter.experiment(live_bank=args.live_bank))
    with TemporaryDirectory(dir=WORK) as tmp:
        compare(Path(tmp), rule, hint, args.live_model, args.show)
    if args.export:
        with snapshot.open("x", encoding="utf-8") as out:
            out.write(hint + "\n")
        print("Снимок для автора в .work/m15/experience.txt")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, TypeError, LookupError, SyntaxError,
            subprocess.SubprocessError) as error:
        sys.exit(f"М15: {error}")
