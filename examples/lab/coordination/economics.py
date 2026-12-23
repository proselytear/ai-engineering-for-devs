"""Accounting for a complete cohort, including work with no accepted result."""
from copy import deepcopy

COLUMNS = ["status", "author_min", "integration_min", "review_min", "queue_min", "machine_min", "calls"]
MODES = ("manual", "one", "two")


def summary(rows, assumptions, cases):
    rates = assumptions["rates"]
    attempts = accepted = opened = retries = human = queue = machine = calls = 0
    elapsed = {}
    for case in cases:
        history = rows[case]
        if not history or history[-1][0] not in ("accepted", "open"):
            raise ValueError("Отсутствует конечная запись")
        if any(row[0] != "retry" for row in history[:-1]):
            raise ValueError("После завершения нельзя регистрировать попытку")
        if any(len(row) != len(COLUMNS) or any(type(n) is not int or n < 0 for n in row[1:])
               for row in history):
            raise ValueError("Ожидались неотрицательные целые значения")
        if sum(row[-1] for row in history) > assumptions["quota_per_change"]:
            raise ValueError("Исчерпан бюджет сценария")
        elapsed[case] = sum(sum(row[1:-1]) for row in history)
        if elapsed[case] > assumptions["observation_minutes"]:
            raise ValueError("Данные выходят за окно наблюдения")
        for status, coding, integration, review, waiting, running, count in history:
            attempts += 1
            accepted += status == "accepted"
            opened += status == "open"
            retries += status == "retry"
            human += coding + integration + review
            queue += waiting
            machine += running
            calls += count
    costs = dict(human=human * rates["human_min"], machine=machine * rates["machine_min"],
                 queue=queue * rates["reserved_queue_min"], calls=calls * rates["call"])
    total = sum(costs.values())
    return dict(cases=list(cases), attempts=attempts, accepted=accepted, open=opened,
                repeats=retries, human_min=human, queue_min=queue, machine_min=machine,
                calls=calls, elapsed_min=elapsed, costs=costs, total=total,
                per_accepted=round(total / accepted, 2) if accepted else None)


def arm(data, mode, observed):
    assumptions = deepcopy(data["assumptions"])
    cases = assumptions["cases"]
    rows = data["modes"][mode]
    if data["columns"] != COLUMNS or set(rows) != set(cases):
        raise ValueError("Неполный набор входов или другой формат")
    if mode == "manual" and any(row[-1] for series in rows.values() for row in series):
        raise ValueError("В ручной серии обнаружен вызов модели")
    if mode != observed["mode"] or not observed["passed"]:
        raise ValueError("Локальная проверка не завершена")
    groups = {group: summary(rows, assumptions, [case for case in cases if cases[case] == group])
              for group in sorted(set(cases.values()))}
    return dict(mode=mode, assumptions=assumptions, contract=observed["contract"],
                total=summary(rows, assumptions, cases), groups=groups)


def compare(arms):
    if sorted(row["mode"] for row in arms) != sorted(MODES):
        raise ValueError("Нужны три разных режима")
    differences = sorted({key for section in ("contract", "assumptions")
                          for row in arms for key in set(row[section]) | set(arms[0][section])
                          if key not in row[section] or key not in arms[0][section]
                          or row[section][key] != arms[0][section][key]})
    by_mode = {row["mode"]: row["total"]["per_accepted"] for row in arms}
    return dict(comparable=not differences, differences=differences,
                per_accepted=None if differences else by_mode)


def reweight(arms, weights):
    if not compare(arms)["comparable"]:
        raise ValueError("Разные условия опытов")
    if set(weights) != set(arms[0]["groups"]) or min(weights.values()) <= 0:
        raise ValueError("Нужен положительный вес для каждой группы")
    adjusted = {}
    for row in arms:
        costs = {group: item["per_accepted"] for group, item in row["groups"].items()}
        if any(value is None for value in costs.values()):
            adjusted[row["mode"]] = None
        else:
            adjusted[row["mode"]] = sum(costs[k] * weights[k] for k in costs) / sum(weights.values())
    return dict(weights=weights, per_accepted=adjusted)


def compare_groups(data, observations):
    arms = [arm(data, mode, observations[mode]) for mode in MODES]
    changed = deepcopy(data)
    changed["assumptions"]["cases"].pop("s2")
    changed["modes"]["two"].pop("s2")
    alternate = arm(changed, "two", observations["two"])
    return dict(arms=arms, matched=compare(arms), alternate=alternate,
                same_mix=reweight(arms, {"simple": 1, "complex": 1}),
                more_simple=reweight(arms, {"simple": 3, "complex": 1}),
                mismatched=compare([*arms[:2], alternate]))
