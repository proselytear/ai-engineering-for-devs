"""М21. Синтетический инцидент и протокол двух групп."""
from statistics import median

from .common import DATA, read, require, rows, write


def diagnose(events, deployments, project, run):
    selected = sorted((r for r in events if r["project"] == project and r["run"] == run),
                      key=lambda r: int(r["seq"]))
    by_name = {}
    for row in selected:
        by_name.setdefault(row["event"], []).append(row)
    result = {"project": project, "run": run, "conclusion": "unknown", "timeline": selected,
              "attempts": len(by_name.get("received", [])),
              "unique_events_received": len({r["event_id"] for r in by_name.get("received", [])})}
    if any(len(by_name.get(name, [])) != 1 for name in ("queue.read", "claim", "started")):
        return result
    initial, claim, started = [by_name[name][0] for name in ("queue.read", "claim", "started")]
    if not all(row["attempt"] == claim["attempt"] and row["instance"] == claim["instance"]
               for row in (initial, started)):
        return result
    if not claim["attempt"] or not claim["instance"]:
        return result
    order = [row["event"] for row in selected if row["event"] != "received"]
    if order == ["queue.read", "claim", "started", "cancel.refused"] and claim["rows"] == "1":
        result.update(conclusion="C2", key=by_name["cancel.refused"][0]["key"])
    if order == ["queue.read", "cancel.accepted", "claim", "started"] and claim["rows"] == "0":
        instance = started["instance"]
        actual = deployments["observed"].get(instance)
        expected = deployments["approved"].get(instance)
        result.update(conclusion="C1_violated", key=by_name["cancel.accepted"][0]["key"],
                      attempt=started["attempt"], instance=instance, actual=actual, expected=expected,
                      mismatch=(actual != expected) if actual and expected else None)
    return result


def compare(records):
    seen = set()
    for r in records:
        pair = r["person"], r["set"]
        require(pair not in seen, "Человек видел случай повторно")
        seen.add(pair)
        expected = "assistant" if (r["team"], r["set"]) in {("1", "A"), ("2", "B")} else "solo"
        require(r["mode"] == expected, "Нарушена схема групп")
        require(0 < int(r["minutes"]) <= 15 and (r["confirmed"] == "1" or r["minutes"] == "15"),
                "Проверьте срок измерения")
    require(all((person, case) in seen for person, _ in seen for case in ("A", "B")),
            "Неполная пара наблюдений")
    results = {}
    for mode in ("assistant", "solo"):
        group = [r for r in records if r["mode"] == mode]
        require({r["set"] for r in group} == {"A", "B"}, "Не хватает второго набора")
        complete = [int(r["minutes"]) for r in group if r["confirmed"] == "1"]
        results[mode] = {"cases": len(group), "unfinished": len(group) - len(complete),
                         "median_confirmed_min": median(complete) if complete else None,
                         "wrong_causes": sum(int(r["wrong_causes"]) for r in group),
                         "false_alarms": sum(int(r["false_alarms"]) for r in group)}
    return results


def run(directory):
    events, deployments = rows(DATA / "events.csv"), read(DATA / "deployments.json")
    reports = {run: diagnose(events, deployments, "demo", run) for run in ("run-42", "run-43")}
    primary, neighbour = reports["run-42"], reports["run-43"]
    report = {"source": "synthetic", "passed": (primary["conclusion"] == "C1_violated"
              and primary["mismatch"] is True and neighbour["conclusion"] == "C2"),
              "runs": reports, "trials": compare(rows(DATA / "trials.csv"))}
    write(directory / "report.json", report)
    return report
