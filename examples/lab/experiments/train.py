"""Логистическая регрессия для приоритета обращений. Внешних зависимостей нет."""
from collections import defaultdict
from math import exp
import platform

from .common import DATA, digest, read, require, rows, sha, table, write

FEATURES = ["bias", "accepted", "conflict", "started", "retries_capped_2_divided_by_2"]
PARAMETERS = {"steps": 500, "rate": 0.25, "l2": 0.01}
COST_FN = 3
COST_FP = 1
SPLITS = {"train": [10, 300], "tune": [310, 450], "holdout": [460, 640], "monitor": [650, 830]}


def aggregate(records):
    """Одно наблюдение на источник. Не используем ни поздние попытки, ни ответы расследования."""
    groups = defaultdict(dict)
    for row in records:
        group = groups[row["source"]]
        require(group.setdefault(row["event"], row) == row, "Противоречивый дубль события")
    cases = []
    for key, group in sorted(groups.items()):
        entries = list(group.values())
        for field in ("report", "label", "template", "reviewed"):
            require(len({row[field] for row in entries}) == 1, f"Разные {field} у {key}")
        report = int(entries[0]["report"])
        early = sorted((r for r in entries if int(r["observed"]) <= report),
                       key=lambda r: (int(r["observed"]), r["event"]))
        require(early, f"Нет наблюдения до обращения {key}")
        last = early[-1]
        status = int(last["status"])
        label = int(last["label"]) if last["label"] else None
        require(status in (0, 200, 409) and label in (None, 0, 1), f"Неверные поля в {key}")
        require(label is None or int(last["reviewed"]) > report, "Проверьте время разметки")
        seen = None if any(r["started"] == "" for r in early) else max(int(r["started"]) for r in early)
        require(seen in (None, 0, 1), f"Неверный признак старта {key}")
        cases.append({"source": key, "report": report, "template": last["template"], "label": label,
                      "status": status, "started": seen, "retries": len(early) - 1})
    return cases


def load(name, used):
    path = DATA / f"{name}.csv"
    data = rows(path)
    cases = aggregate(data)
    lower, upper = SPLITS[name]
    sources = {c["source"] for c in cases}
    require(not sources.intersection(used), "Один источник попал в разные части")
    require(cases and all(lower <= c["report"] <= upper for c in cases), "Нарушена граница времени")
    if name in ("train", "tune"):
        require(all(int(r["reviewed"]) < upper + 10 for r in data if r["reviewed"]),
                "Разметка ещё не была доступна к следующему периоду")
    used.update(sources)
    return cases, {"sha256": sha(path.read_bytes()), "rows": len(data), "cases": len(cases),
                   "sources": sorted(sources), "unknown": sum(c["label"] is None for c in cases),
                   "time_range": [lower, upper]}


def vector(case):
    require(case["started"] is not None, "Признак старта пропал. Верните правило")
    return [1, int(case["status"] == 200), int(case["status"] == 409),
            case["started"], min(case["retries"], 2) / 2]


def probability(weights, features):
    z = sum(w * f for w, f in zip(weights, features, strict=True))
    return 1 / (1 + exp(-z))


def fit(cases):
    examples = [(vector(c), c["label"]) for c in cases if c["label"] is not None]
    require({y for _, y in examples} == {0, 1}, "Для обучения нужны оба класса")
    weights = [0.0] * len(FEATURES)
    for _ in range(PARAMETERS["steps"]):
        gradient = [0.0] * len(weights)
        for x, label in examples:
            error = probability(weights, x) - label
            for index, value in enumerate(x):
                gradient[index] += error * value
        for index, value in enumerate(gradient):
            penalty = PARAMETERS["l2"] * weights[index] if index else 0
            weights[index] -= PARAMETERS["rate"] * (value / len(examples) + penalty)
    return weights


def predictions(cases, weights, threshold):
    result = []
    for case in cases:
        score = probability(weights, vector(case)) if case["started"] is not None else None
        result.append({**case, "rule": int(case["status"] == 200), "probability": score,
                       "model": int(score >= threshold) if score is not None else None})
    return result


def metrics(data, key):
    counts = dict(TP=0, TN=0, FP=0, FN=0)
    for item in data:
        require(item[key] in (0, 1), "Для части обращений нет решения")
        if item["label"] is not None:
            code = ("T" if item["label"] == item[key] else "F") + ("P" if item[key] else "N")
            counts[code] += 1
    return {**counts, "cases": len(data), "unknown": len(data) - sum(counts.values()),
            "queue": sum(d[key] for d in data), "cost": COST_FN * counts["FN"] + COST_FP * counts["FP"]}


def prepare(directory):
    used = set()
    train, first = load("train", used)
    tune, second = load("tune", used)
    weights = fit(train)
    scores = [{"threshold": i / 10, **metrics(predictions(tune, weights, i / 10), "model")}
              for i in range(1, 10)]
    best = min(scores, key=lambda row: (row["cost"], row["queue"], row["threshold"]))
    model = {"source": "synthetic", "python": platform.python_version(), "dependencies": "stdlib",
             "features": FEATURES, "weights": weights, "parameters": PARAMETERS,
             "loss": {"FN": COST_FN, "FP": COST_FP}, "splits": SPLITS,
             "data": {"train": first, "tune": second}, "threshold": best["threshold"],
             "seen_templates": sorted({c["template"] for c in train + tune})}
    table(directory / "thresholds.csv", scores)
    write(directory / "model.json", model)
    record = {"passed": True, "phase": "threshold_fixed", "source": "synthetic",
              "model": digest(model), "threshold": best["threshold"]}
    write(directory / "sealed.json", record)
    return record


def score(directory):
    require(not (directory / "report.json").exists(), "Итоговый набор уже оценён в этом опыте")
    model = read(directory / "model.json")
    require(digest(model) == read(directory / "sealed.json")["model"], "Модель или порог изменились")
    require(model["features"] == FEATURES and model["loss"] == {"FN": COST_FN, "FP": COST_FP},
            "Изменились признаки или цена ошибок")
    used = set()
    for name in ("train", "tune"):
        _, evidence = load(name, used)
        require(model["data"][name] == evidence, "Изменились исходные данные")
    holdout, dataset = load("holdout", used)
    rows_test = predictions(holdout, model["weights"], model["threshold"])
    table(directory / "predictions.csv", rows_test)
    transfer = [r for r in rows_test if r["template"] not in model["seen_templates"]]
    require(transfer, "Нет новых шаблонов для проверки переноса")
    compare = {k: metrics(rows_test, k) for k in ("rule", "model")}
    monitor, monitoring = load("monitor", used)
    observed = predictions(monitor, model["weights"], model["threshold"])
    missing = sum(c["started"] is None for c in observed)
    selected = "model" if compare["model"]["cost"] < compare["rule"]["cost"] else "rule"
    current = "rule" if missing else selected
    report = {"passed": True, "source": "synthetic", "phase": "scored", "model": digest(model),
              "threshold": model["threshold"], "holdout": dataset, "quality": compare,
              "transfer": {k: metrics(transfer, k) for k in ("rule", "model")}, "selected": selected,
              "monitor": {"data": monitoring, "missing_start": missing, "active": current,
                          "alert": "check_collection" if missing else None,
                          "after_labels": metrics(observed, current),
                          "same_rule_previous_period": compare["rule"]}}
    write(directory / "report.json", report)
    return report


def run(directory, prepare_only=False):
    first = prepare(directory)
    return first if prepare_only else score(directory)
