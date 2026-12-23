"""Детерминированные вымышленные условия. Повторный запуск вручную восстанавливает CSV."""
from .common import DATA, table

# Форма ранних данных, ответы, признаки старта, метка позднего разбора.
PATTERNS = [
    ("conflict", [409], [1], 0),
    ("normal", [200], [0], 0),
    ("ack_lost", [0, 200], [0, 0], 0),
    ("stale_worker", [200], [1], 1),
    ("unrelated_start", [200], [1], 0),
    ("stale_worker", [200, 200], [0, 1], 1),
    ("late_receipt", [0], [1], 1),
    ("retry_conflict", [409, 409], [1, 1], 0),
    ("receipt_lost", [0], [0], 0),
    ("second_notice", [200, 200, 200], [0, 0, 0], 1),
    ("stale_worker", [200], [1], 1),
    ("uncertain", [0], [1], ""),
    ("normal", [200], [0], 0),
    ("normal", [200], [0], 0),
    ("conflict", [409], [1], 0),
]
TRANSFER = [
    ("double_delivery", [200], [0], 1),
    ("clock_skew", [200], [1], 0),
    ("partial_outage", [0, 0], [1, 1], 1),
    ("partial_outage", [0, 0], [0, 0], 0),
]


def create(first, samples, missing=False):
    data = []
    for index, (template, responses, starts, label) in enumerate(samples, first):
        report = index * 10
        key = f"S{index:03}"
        for attempt, (status, seen) in enumerate(zip(responses, starts, strict=True), 1):
            data.append(dict(source=key, event=f"{key}-{attempt}", observed=report-6+attempt,
                             report=report, status=status, started="" if missing and index % 4 == 0 else seen,
                             template=template, reviewed=report+2 if label != "" else "", label=label))
        if index % 5 == 0:
            data.append(data[-1].copy())  # Повтор той же доставки.
        if index % 7 == 0:
            data.append({**data[-1], "event": f"{key}-future", "observed": report+1, "started": 1})
    return data


def generate():
    for name, first, samples in [
        ("train", 1, PATTERNS * 2), ("tune", 31, PATTERNS),
        ("holdout", 46, PATTERNS + TRANSFER), ("monitor", 65, PATTERNS + TRANSFER),
    ]:
        table(DATA / f"{name}.csv", create(first, samples, name == "monitor"))

    from .train import fit, load, predictions
    seen = set()
    training, _ = load("train", seen)
    weights = fit(training)
    for name in ("tune", "holdout"):
        examples, _ = load(name, seen)
        values = predictions(examples, weights, 0.5)
        sheet = [{field: row[field] for field in ("source", "status", "started", "retries",
                  "rule", "probability", "label")} for row in values]
        if name == "holdout":
            table(DATA / "holdout_key.csv", [{"source": r["source"], "label": r["label"]} for r in sheet])
            for row in sheet:
                row["label"] = ""
        table(DATA / f"{name}_sheet.csv", sheet)


if __name__ == "__main__":
    generate()
