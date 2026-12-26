"""Один шаг декодирования. Учебные числа, без сети и без загрузки модели."""
import argparse
import json
import math
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
WORK = Path(".work/u01")


def softmax(logits):
    peak = max(logits.values())
    weights = {k: math.exp(x - peak) for k, x in logits.items()}
    total = math.fsum(weights.values())
    return {k: weight / total for k, weight in weights.items()}


def nucleus(probs, top_p):
    """Равные вероятности сохраняют порядок входа. На выходе сумма снова 1."""
    if not 0 < top_p <= 1:
        raise ValueError("Нужно 0 < top-p ≤ 1.")
    ordered = sorted(probs, key=probs.get, reverse=True)
    keep = {}
    mass = 0.0
    for token in ordered:
        keep[token] = probs[token]
        mass += probs[token]
        if top_p < 1 and mass >= top_p:
            break
    return {k: v / mass for k, v in keep.items()}


def choose(probs, point):
    """Одна заданная точка на отрезке. Внутренний генератор движка не нужен."""
    if not 0 <= point < 1:
        raise ValueError("Нужно 0 ≤ point < 1.")
    edge = 0.0
    for token, prob in probs.items():
        edge += prob
        if point < edge:
            return token
    return next(reversed(probs))  # погрешность суммы с плавающей точкой


def label(title, q, labels):
    return labels[0] if q in title else labels[1]


def show(probs, labels, top_p, point):
    """Четыре опыта на одной строке логитов. Ограничение меток до top-p."""
    pair_mass = sum(probs[k] for k in labels)
    if any(probs[k] <= 0 for k in labels):
        raise ValueError("Нужны две метки с ненулевой вероятностью.")
    pair = {k: probs[k] / pair_mass for k in labels}
    records = []
    for mode, base in (("словарь", probs), ("пара", pair)):
        for p in (1.0, top_p):
            final = nucleus(base, p)
            selected = choose(final, point)
            record = dict(mode=mode, top_p=p, size=len(final),
                          labels={k: final.get(k, 0.0) for k in labels},
                          selected=selected)
            records.append(record)
            weights = " ".join(f"{k}={v:.7g}" for k, v in record["labels"].items())
            print(f"{mode:7} p={p:g}  осталось {len(final):5}  {weights}  выбор {selected}")
    return records


def verify(data, probs, full):
    # Независимые ожидания для обоих регистров, включая допустимую ошибку.
    labels = ("Y", "N")
    for row in data["controls"]:
        token = row["proposed"]
        allowed = token in nucleus(probs, row["top_p"])
        correct = token == label(data["title"], row["q"], labels)
        if allowed is not row["allowed"] or correct is not row["correct"]:
            raise ValueError(f"Контроль расходится с расчётом: {row}")
    if not math.isclose(probs["Y"], 1 / (1 + math.exp(-1))) or len(data["controls"]) != 4:
        raise ValueError("Изменились опорные данные для контроля.")
    if (list(nucleus(full, 0.4)) != ["?"] or list(nucleus(full, 0.8)) != ["?", "Y"]
            or choose(nucleus(probs, 1), 0.90) != "N"
            or choose(nucleus(probs, 0.4), 0.90) != "Y"):
        raise ValueError("Разошлись выбор по словарю и контрольные наборы.")
    print("Отдельный контроль p=0.4 пройден. Для Av метка Y допустима, но ошибочна. N верна, но исключена.")


def replay(top_p, point):
    profile = json.loads((HERE / "observation.json").read_text(encoding="utf-8"))
    print("Сохранённые логиты, без инференса.", profile["model"], profile["revision"])
    if [case["q"] for case in profile["cases"]] != ["av", "Av"]:
        raise ValueError("Для сравнения нужны два регистра q.")
    for case in profile["cases"]:
        q, ids = case["q"], case["ids"]
        labels, scores = case["labels"], case["original_logits"]
        target = label("Java", q, ("Y", "N"))
        if not (len(ids) == case["length"] == case["position"] + 1
                and len(scores) == profile["vocab"] and case["target"] == target
                and case["prompt"] == profile["template"].format(q=q, yes="Y", no="N")):
            raise ValueError("Проверьте шаблон, длину, позицию и целевую метку.")
        for token in ("Y", "N"):
            error = abs(case["projected"][token] - scores[labels[token]])
            if max(error, case["max_delta"][token]) > profile["tolerance"]:
                raise ValueError("Расхождение превышает допуск записи.")
        full = softmax(dict(enumerate(scores)))
        loss = -math.log(full[labels[target]])
        if not math.isclose(loss, case["loss"], abs_tol=1e-8):
            raise ValueError("Потеря расходится с полной строкой логитов.")
        print(f"q={q}  длина {len(ids)}  метки {labels}  B1={target}  потеря={loss:.6f}")
        rows = show(full, [labels["Y"], labels["N"]], top_p, point)
        if top_p == profile["top_p"] and point == profile["point"]:
            if [r["selected"] for r in rows] != [r["selected"] for r in case["modes"]]:
                raise ValueError("Контрольный выбор не воспроизведён.")


def student(probs):
    """Только явный запуск собственного правила. Общий Harness работает на записи."""
    sys.path.insert(0, str(HERE.parents[1]))
    from harness import Hooks, run

    path = WORK / "review.py"
    if not path.is_file():
        raise ValueError("Сначала напишите функцию allow в .work/u01/review.py.")
    allow = runpy.run_path(str(path)).get("allow")
    if not callable(allow):
        raise ValueError("Нужна функция allow(probs, top_p, token).")
    # Здесь вход ограничен двумя метками. Второй профиль меняет их порядок по весу.
    for pair, p in ((probs, 0.4), (probs, 0.8), ({"Y": 0.25, "N": 0.75}, 0.75),
                    ({"Y": 0.5, "N": 0.5}, 0.4)):
        for proposed in ("Y", "N", "?"):
            expected = proposed in nucleus(pair, p)

            def review(result):
                verdict = allow(pair.copy(), p, result["answer"])
                if type(verdict) is not bool:
                    raise TypeError("Функция allow должна вернуть bool.")
                return verdict

            hooks = Hooks(
                retrieve=lambda _: "B1. title=Java, q=Av. Y означает включить, N исключить.",
                model=lambda _: proposed,  # воспроизведение ровно одного события
                review=review,
            )
            result = run("B", hooks=hooks, task_id="u01-Av", work=WORK)
            status = ("ok", "complete") if expected else ("denied", "review")
            if (result["status"], result["reason"]) != status or result["spec_rev"] != "B1":
                raise ValueError(f"Проверьте {pair}, p={p}, метку {proposed}. "
                                 f"Получено {result['status']}/{result['reason']}. См. {result['log']}")
            print(f"p={p:g}  Y={pair['Y']:.4f}  {proposed}  {result['status']}  {result['log']}")
    print("Harness проверил 12 записей. Правило допуска не оценивает смысл.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--top-p", type=float, default=0.4)
    parser.add_argument("--point", type=float, default=0.90)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--student", action="store_true", help="выполнить собственный review.py")
    modes.add_argument("--record", action="store_true", help="пересчитать сохранённые логиты CPU")
    args = parser.parse_args()
    if args.record:
        replay(args.top_p, args.point)
        return
    data = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))
    h = data["hidden"]
    if any(len(row) != len(h) for row in data["rows"].values()):
        raise ValueError("Ширины весов и вектора не совпадают.")
    logits = {k: sum(x * w for x, w in zip(h, row))
              for k, row in data["rows"].items()}
    if logits != {"Y": 2, "N": 1, "?": 3} or data["queries"] != ["av", "Av"] or data["title"] != "Java":
        raise ValueError("Нарушена контрольная проекция или изменились примеры B1.")
    probs = softmax(logits)
    pair = softmax({k: logits[k] for k in ("Y", "N")})
    print(f"Учебный словарь. Логиты {logits}, точка {args.point:g}.")
    rows = show(probs, ("Y", "N"), args.top_p, args.point)
    for q in data["queries"]:
        target = label(data["title"], q, ("Y", "N"))
        loss = -math.log(probs[target])
        print(f"q={q}  B1={target}  потеря={loss:.6f}  "
              f"после фильтра пары P({target})={rows[-1]['labels'][target]:.6f}")
    verify(data, pair, probs)
    if args.student:
        student(pair)


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    try:
        main()
    except Exception as exc:
        sys.exit(f"Проверка У01 остановлена. {exc}")
