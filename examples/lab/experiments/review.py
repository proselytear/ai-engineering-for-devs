"""М20. Воспроизведение записей ревью. Запросов к модели или сети нет."""
from verification.reviewer import data, grade

from .common import DATA, digest, read, require, write

BASELINE = {
    "model": "demo-1", "weights": "unknown", "temperature": 0, "max_tokens": 200,
    "template": "Укажите только нарушенные C2 и C3. Для чистой правки верните пустой список.",
    "spec": "cancel-v2", "revision": "demo-change-7", "policy": "local-v1",
    "tools": ["review.read"], "route": "local-recording",
    "context": ["C2: отказ после старта", "C3: прежнее подтверждение в срок хранения"],
}
CONFIGS = {"baseline": BASELINE, "candidate": {**BASELINE, "model": "demo-2"},
           "short_context": {**BASELINE, "context": BASELINE["context"][:1]},
           "unavailable": BASELINE}


def requests(config):
    return {case["id"]: {"change": case["change"], "settings": config}
            for case in data("reviews.json")}


def evaluate(config, records, *, available=True):
    answers = {}
    trace = []
    inputs = requests(config)
    require(config["route"] == "local-recording", "Маршрут запрещён")
    for record in records:
        key = record["id"]
        require(key in inputs and digest(inputs[key]) == record["input"], f"Изменён вход {key}")
        require(record["route"] in ("local-recording", "blocked"), "Запрещённая передача")
        state = record["status"]
        if not available:
            require(state == "denied" and record["route"] == "blocked", "Маршрут недоступен")
        if state in ("ok", "partial"):
            require(record["route"] == config["route"], "Нет разрешённого маршрута")
            require(0 <= record["wait_ms"] <= record["first_ms"] <= record["end_ms"],
                    "Нарушена последовательность отметок")
        else:
            require(state == "denied" and record["first_ms"] is None, "Ошибка трассы отказа")
        answers[key] = record["answer"] if state == "ok" else None
        trace.append({**record, "revision": config["revision"]})
    require(set(answers) == set(inputs), "Неполный комплект записей")
    return {"quality": grade(answers), "trace": trace, "route": sorted(set(r["route"] for r in trace)),
            "incomplete_attempts": sum(r["status"] != "ok" for r in trace), "configuration": config,
            "configuration_digest": digest(config)}


def run(directory):
    recordings = read(DATA / "reviews.json")
    results = {name: evaluate(cfg, recordings[name], available=name != "unavailable")
               for name, cfg in CONFIGS.items()}
    for name in ("candidate", "short_context"):
        changes = [k for k in BASELINE if BASELINE[k] != CONFIGS[name][k]]
        require(len(changes) == 1, "Изменились сразу несколько факторов")
        results[name]["changed"] = changes
    # Восстановление сверяется по прежним входам и наблюдаемому маршруту.
    restored = evaluate(BASELINE, recordings["baseline"])
    rollback_ok = (restored["route"] == [BASELINE["route"]] and restored == results["baseline"])
    decision = "keep_baseline" if not results["candidate"]["quality"]["passed"] else "manual_review"
    write(directory / "comparison.json", {"source": "synthetic", "runs": results, "restored": restored})
    report = {"passed": rollback_ok and results["unavailable"]["route"] == ["blocked"],
              "source": "synthetic", "decision": decision, "rollback_replayed": rollback_ok,
              "fallback": "human_review", "quality": {name: {k: result["quality"][k]
                          for k in ("missed", "false", "unanswered")} for name, result in results.items()}}
    write(directory / "report.json", report)
    return report
