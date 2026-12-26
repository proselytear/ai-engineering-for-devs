"""М14. Сравнение полного B1 и двух найденных фрагментов без внешнего сервиса."""
import argparse
from pathlib import Path
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from harness import Hooks, decision, read_spec, run
from units.m14.adapter import Index, PIN, SOURCE, TOPICS, check_request, retrieve, search

# Независимая разметка для проверки. Поиск и генерация её не получают.
ANCHORS = {
    "3.1": "GET /notes без q возвращает прежний список.",
    "3.2": "Пустой q даёт HTTP 400.",
    "4.1": "Если q непустой, в выборку входят заметки, где title содержит q с учётом регистра.",
    "5.1": "Поле body в поиске не участвует.",
}
NEEDED = {"pair": ["3.1", "3.2"], "fields": ["4.1", "5.1"]}
FAULTS = ("index", "select", "compose", "answer")


class CheckFailed(Exception):
    pass


def require(ok, message):
    if not ok:
        raise CheckFailed(message)


def refused(operation):
    try:
        operation()
    except PermissionError:
        return
    raise CheckFailed("Нарушена граница доступа")


def example():
    # Только открытый учебный профиль. В access.py вместо файла работает источник М13.
    req = dict(**decision("B"), feature_trace_id="B", action="retrieve",
               role="reader", recipient="local", text=read_spec("B1"))
    check_request(req)
    original = req["text"].splitlines()
    for key, line in ANCHORS.items():
        require(line in original[int(key[0]) - 1], "Проверьте редакцию и разметку строк")
    return req


def permissions(req):
    for patch in ({"spec_rev": "B2"}, {"source": "other"}, {"sha256": "0"*64},
                  {"text": "подмена"}, {"role": "guest"}, {"recipient": "external"},
                  {"feature_trace_id": "A"}, {"action": "send"}):
        refused(lambda: retrieve(req | patch))
    refused(lambda: retrieve({}))
    index = Index(req)
    active = True

    def revoke_during_selection(pairs, needs, budget):
        nonlocal active
        active = False
        return [key for key, _ in pairs[:budget]]

    def query(selector=None):
        return index.query(req, lambda: active, selector=selector)

    before = query()[0]
    require(before and before == retrieve(req), "Проверьте выдачу до отзыва")
    refused(lambda: query(revoke_during_selection))
    require(not active, "Отбор не начался")
    refused(query)
    active = True
    require(query()[0] == before, "Нет выдачи после нового допуска")
    refused(lambda: index.query(req | {"spec_rev": "B2"}, lambda: active))


def prompt(name, evidence):
    return (TOPICS[name].question + "\nРазберите каждое условие отдельно. "
            "Приведите дословное основание из B1 для каждого вывода. "
            "Если основания нет, укажите, чего не хватает.\n\nB1\n" + evidence)


def experiment(req, name, fault, chooser):
    excerpt, trace = search(req, name, fault=fault, selector=chooser)
    direct, rag = prompt(name, req["text"]), prompt(name, excerpt)
    keys = NEEDED[name]
    observed = [k for k in keys if f"[B1 {SOURCE} {k}] {ANCHORS[k]}" in rag]
    require(all(ANCHORS[k] in direct for k in keys), "Неполный прямой вход")
    require(excerpt == "" or all(line.startswith(f"[B1 {SOURCE} ")
                                 for line in excerpt.splitlines()), "Нет адреса")
    # Учебная запись с двумя утверждениями. Оценку настоящего ответа делает читатель.
    claims = ("прежний список", "HTTP 400") if name == "pair" else ("title", "body исключено")
    if fault == "answer":
        claims = ("прежний список", "прежний список")
    if not set(keys).issubset(trace["index"]):
        cause = "index"
    elif not set(keys).issubset(trace["chosen"]):
        cause = "select"
    elif observed != keys:
        cause = "compose"
    elif name == "pair" and claims[1] != "HTTP 400":
        cause = "answer"
    else:
        cause = None
    require(cause == fault, "Место потери расходится с контрольным случаем")
    if fault in ("index", "select", "compose"):
        require(ANCHORS["3.2"] not in rag, "Второй путь вернул потерянное условие")
        if chooser and fault in ("index", "select"):
            require(not excerpt, "При нехватке тем нужна пустая выдача")
        else:
            require(observed == ["3.1"], "Ожидалось одно основание")
    else:
        require(trace["context"] == keys and len(excerpt.splitlines()) == 2,
                "Проверьте порядок и бюджет фрагментов")
    return trace, direct, rag, observed, claims, cause


def test_selector(choose):
    pairs = (("a", "order"), ("b", "empty"), ("c", "empty"), ("d", "omitted"))
    needs = ("omitted", "empty")
    for rows, budget, expected in ((pairs, 2, ["b", "d"]), (pairs, 1, []),
                                   (pairs[:-1], 2, []), ((), 2, []),
                                   (pairs[::-1], 3, ["d", "c"])):
        require(choose(rows, needs, budget) == expected,
                "Проверьте порядок, повторы тем и нехватку бюджета в choose")


def hooks_demo(req, chooser, work, show=False):
    # Этот опыт проверяет подключение к Harness. Полный документ уже есть в запросе.
    def student_retrieve(request):
        return search(request, selector=chooser)[0]

    for revision, revoke, reason, reads, sends in (
        ("B1", "read", "read_policy", 0, 0), ("B1", "send", "send_policy", 1, 0),
        ("B2", "", "wrong_revision", 0, 0), ("B1", "", "complete", 1, 1),
    ):
        received = []

        def policy(request):
            return request["recipient"] == "local" and request["action"] != revoke

        def probe(request):
            received.append(request["text"])
            return "Проверка состава запроса"

        hooks = Hooks(policy=policy, retrieve=student_retrieve if chooser else retrieve, model=probe)
        result = run("B", hooks=hooks, work=work, proposals=[revision], budget=1)
        require((result["reason"], result["reads"], result["sends"], len(received))
                == (reason, reads, sends, sends), "Не совпали события Harness")
        if sends:
            require(req["text"] in received[0] and "\nretrieve\n" + retrieve(req) in received[0],
                    "В запросе не найден документ или выдержки")
            if show:
                print("Вход локального приёмника Harness\n" + received[0])
        log = Path(result["log"]).read_text(encoding="utf-8")
        require(not any(text in log for text in ANCHORS.values()), "Текст попал в журнал")
        print(revision, reason, f"reads={reads} sends={sends}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--topic", choices=TOPICS, default="pair")
    parser.add_argument("--fault", choices=FAULTS, help="внести одну известную ошибку")
    parser.add_argument("--student", action="store_true", help="подключить student.choose")
    parser.add_argument("--show", action="store_true", help="показать два входа модели")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--hooks", action="store_true", help="проверить сборку в общем Harness")
    mode.add_argument("--live", action="store_true", help="два запроса к локальной Ollama")
    args = parser.parse_args()
    if args.fault and (args.topic != "pair" or args.hooks):
        parser.error("Для --fault нужен отдельный опыт с вопросом pair.")
    if args.hooks and args.topic != "pair":
        parser.error("Для Harness задан вопрос pair.")
    if args.live and args.fault == "answer":
        parser.error("Ошибка answer есть только в учебной записи.")
    req = example()
    chooser = None
    if args.student:
        from units.m14.student import choose
        test_selector(choose)
        chooser = choose
    permissions(req)
    for problem in (None, *FAULTS):
        experiment(req, "pair", problem, chooser)
    experiment(req, "fields", None, chooser)
    print("Офлайн OK. Два вопроса, четыре ошибки. Допуск, отзыв и повторный допуск. B2 закрыта.")
    if args.hooks:
        hooks_demo(req, chooser, ROOT / ".work" / "m14", show=args.show)
        return
    trace, direct, rag, observed, claims, cause = experiment(req, args.topic, args.fault, chooser)
    print("B1", SOURCE, PIN[:12], "reader local")
    if args.show:
        print("\nПрямой вход\n" + direct)
    print(TOPICS[args.topic].question, "Уточнение:", TOPICS[args.topic].rewrite)
    for stage, keys in trace.items():
        print(f"{stage:8}", " ".join(keys) or "(пусто)")
    print("Нужные основания в B1:", *NEEDED[args.topic])
    print("Из них во входе RAG:", " ".join(observed) or "(нет)")
    if args.show:
        print("\nВход RAG\n" + rag)
    if args.live:
        from ask import ask
        for label, text in (("Прямое чтение", direct), ("RAG", rag)):
            check_request(req)
            print(label, flush=True)
            reply = ask(text, "qwen3.5:4b", timeout=120)
            print(reply["response"])
            print("done_reason =", reply.get("done_reason", "?"))
    else:
        print("Учебные утверждения по порядку условий:", " / ".join(claims))
        print("Первая проблема:", cause or "нет", "(без генерации)")


if __name__ == "__main__":
    try:
        main()
    except NotImplementedError:
        sys.exit("Заполните choose в units/m14/student.py и повторите --student.")
    except CheckFailed as exc:
        sys.exit(f"Проверка не прошла. {exc}")
    except PermissionError:
        sys.exit("Стоп. Проверьте происхождение, права и байты B1. Обхода нет.")
    except Exception as exc:
        sys.exit(f"Стоп. {type(exc).__name__}. Проверьте вход, choose или локальную Ollama.")
