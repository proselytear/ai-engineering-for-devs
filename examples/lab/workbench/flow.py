"""М07. Парный опыт на одинаковом потоке. Секунды и исходы проверок синтетические."""
import argparse
from collections import defaultdict, deque
from pathlib import Path
from statistics import median

from product import Lab
from verification.manifest import digest, encode, write


def job(run, change, update, sent, duration, *, at=None, branch="main", project="demo",
        group="planned", revision=None, result="pass", independent=True):
    return {"event": "event-" + run, "run": run, "change_id": change, "update_no": update,
            "project": project, "branch": branch, "group": group,
            "revision": revision or f"{change}-{update}", "sent": sent,
            "arrived": sent if at is None else at, "duration": duration,
            "checks": {"unit": "pass", "integration": result}, "independent": independent}


def fixture():
    # Позднее обновление B-2, повторное сообщение B-3 и второй запуск B-3 имеют разный смысл.
    b3 = job("b3", "B", 3, 40, 480)
    jobs = [
        job("a1", "A", 1, 0, 900, group="urgent"),
        job("b1", "B", 1, 10, 2850),
        job("b2", "B", 2, 20, 120, at=120),
        job("a2", "A", 2, 30, 120, result="fail", group="urgent"),
        b3,
        job("b3-short", "B", 3, 40, 90, at=45, result="skipped"),
        job("side", "B", 3, 50, 120, branch="side"),
        job("author", "D", 1, 60, 180, independent=False),
        job("partial", "E", 1, 65, 90, result="skipped"),
        job("peer", "B", 3, 75, 120, project="peer", group="urgent"),
        {**b3, "arrived": 130},
        job("edge", "F", 1, 6000, 3600, group="urgent"),
        job("late", "G", 1, 6010, 70),
        job("long", "H", 1, 9900, 4100),
        job("waiting", "I", 1, 10000, 45),
    ]
    return {"source": "synthetic", "cohort_close": 10000, "observe_until": 13600,
            "window": 3600, "required": ["unit", "integration"], "workers": 1,
            "min_gain_pp": 5, "events": sorted(jobs, key=lambda x: x["arrived"]),
            "engineer": [{"at": t, "project": "demo", "run": run, "key": "cancel-" + run}
                         for t, run in [(60, "a1"), (100, "b1"), (150, "b2")]]}


def group_id(event):
    return event["project"], event["branch"], event["change_id"]


def unique(stream):
    accepted, duplicates = {}, []
    for row in sorted(stream["events"], key=lambda r: r["arrived"]):
        if row["sent"] > stream["cohort_close"]:
            continue
        key = row["event"]
        if key in accepted:
            if row != {**accepted[key], "arrived": row["arrived"]}:
                raise ValueError(f"Конфликт данных для события {key}")
            duplicates.append({"event": key, "arrived": row["arrived"]})
            continue
        accepted[key] = row
    return list(accepted.values()), duplicates


def simulate(stream, path, enabled):
    """Фиксация старта и отмены выполняется в CI. Освобождение слота идёт по модельным часам."""
    events, duplicates = unique(stream)
    if stream["workers"] != 1 or len({e["run"] for e in events}) != len(events):
        raise ValueError("Для этого профиля нужен один исполнитель и уникальные имена запусков")
    lab = Lab(path)
    if not enabled:
        lab.rollback()
    pending = deque()
    agenda = defaultdict(list)
    for row in events:
        agenda[row["arrived"]].append(("arrive", row))
    for action in stream["engineer"]:
        agenda[action["at"]].append(("decision", action))
    jobs, decisions = {}, []
    busy_until = 0
    end = stream["observe_until"]
    while agenda or pending:
        t = min(min(agenda, default=end + 1), busy_until if pending else end + 1)
        if t > end:
            break
        for kind, row in agenda.pop(t, []):
            run, project = row["run"], row["project"]
            if kind == "arrive":
                lab.enqueue(run, **{k: row[k] for k in ("project", "branch", "change_id", "update_no", "revision")})
                jobs[run] = {**row, "start": None, "finish": None, "cancelled": False}
                pending.append(run)
            else:
                candidates = lab.candidates(project)
                answer = lab.cancel(run, row["key"], project=project)
                decisions.append({**row, "status": answer["status"], "candidates": candidates})
                if answer["status"] == 200:
                    jobs[run]["cancelled"] = True
                    lab.deliver()
        while pending and t >= busy_until:
            task = jobs[pending.popleft()]
            started = lab.start(task["run"], project=task["project"])
            if started["started"]:
                task["start"] = t
                busy_until = t + task["duration"]
                if busy_until <= end:
                    task["finish"] = busy_until

    effects = []
    for run, task in jobs.items():
        state = lab.snapshot(run, project=task["project"])
        effects.append({"run": run, "project": task["project"], "starts": len(state["starts"]),
                        "interrupts": len(state["interrupts"]), "events": len(state["events"]),
                        "notifications": len(state["notifications"])})
    guards = {
        "started_after_cancel": sum(x["starts"] for x in effects if jobs[x["run"]]["cancelled"]),
        "interrupts": sum(x["interrupts"] for x in effects),
        "wrong_target": sum(d["status"] == 200 and d["run"] not in d["candidates"] for d in decisions),
        "effect_mismatch": sum(x["events"] != int(jobs[x["run"]]["cancelled"])
                               or x["notifications"] != x["events"] for x in effects),
    }
    return {"input": digest(stream), "enabled": enabled, "duplicates": duplicates, "jobs": jobs,
            "decisions": decisions, "effects": effects, "guards": guards}


def verdict(task, required, deadline):
    if task["cancelled"]:
        return "cancelled"
    if task["start"] is None:
        return "waiting"
    if task["finish"] is None:
        return "unfinished"
    if not task["independent"]:
        return "not_independent"
    if any(task["checks"].get(check) not in ("pass", "fail") for check in required):
        return "incomplete"
    if task["finish"] > deadline:
        return "late"
    return "fail" if any(task["checks"][k] == "fail" for k in required) else "pass"


def summarize(stream, execution):
    cohorts = defaultdict(list)
    for event in unique(stream)[0]:
        cohorts[group_id(event)].append(event)
    rows = []
    for key, updates in sorted(cohorts.items()):
        latest = max(row["update_no"] for row in updates)
        finalists = [row for row in updates if row["update_no"] == latest]
        source = finalists[0]
        if len({(e["revision"], e["sent"], e["group"]) for e in finalists}) != 1:
            raise ValueError("Разные сведения об одной финальной ревизии")
        sent = source["sent"]
        deadline = sent + stream["window"]
        tasks = [execution["jobs"][r["run"]] for r in finalists if r["run"] in execution["jobs"]]
        outcomes = {r["run"]: verdict(r, stream["required"], deadline) for r in tasks}
        timely = [r for r in tasks if outcomes[r["run"]] in ("pass", "fail")]
        first = min(timely, key=lambda r: r["finish"], default=None)
        start = min((r["start"] for r in tasks if r["start"] is not None), default=None)
        rows.append({"project": key[0], "branch": key[1], "change_id": key[2], "group": source["group"],
                     "update_no": latest, "revision": source["revision"], "sent": sent, "deadline": deadline,
                     "full_window": stream["observe_until"] >= deadline, "outcomes": outcomes,
                     "timely": bool(timely), "winner": first["run"] if first else None,
                     "verdict_s": first["finish"] - sent if first else None,
                     "wait_s": start - sent if start is not None else None,
                     "observed_without_start_s": stream["observe_until"] - sent if start is None else None})
    waits = [r["wait_s"] for r in rows if r["wait_s"] is not None]
    by_group = {}
    groups = sorted({r["group"] for r in rows})
    for name in groups + ["all"]:
        subset = [r for r in rows if name == "all" or r["group"] == name]
        timely = sum(r["timely"] for r in subset)
        censored = sum(not r["full_window"] for r in subset)
        by_group[name] = {"changes": len(subset), "timely": timely, "short_windows": censored,
                          "percent": 100 * timely / len(subset) if not censored else None}
    return {"rows": rows, "groups": by_group, "wait": {"started_changes": len(waits),
            "without_start": len(rows) - len(waits), "median_s": median(waits) if waits else None}}


def mix_control():
    a, b = {"urgent": [18, 20], "planned": [42, 80]}, {"urgent": [54, 60], "planned": [21, 40]}
    def rate(sample, weights):
        return 100 * sum(ok / total * weights[k][1] for k, (ok, total) in sample.items()) / sum(
            count for _, count in weights.values())
    return {"first": a, "second": b, "first_percent": rate(a, a), "second_percent": rate(b, b),
            "second_at_first_mix_percent": rate(b, a)}


def run(directory, observe_until=None):
    stream = fixture()
    if observe_until is not None:
        if observe_until < stream["cohort_close"]:
            raise ValueError("Окно должно покрыть приём потока")
        stream["observe_until"] = observe_until
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    write(directory / "input.json", stream)
    reports = {}
    for mode in ("off", "on"):
        experiment = simulate(stream, directory / f"{mode}.db", mode == "on")
        metrics = summarize(stream, experiment)
        write(directory / f"{mode}.json", {**experiment, **metrics})
        reports[mode] = {"input": experiment["input"], "groups": metrics["groups"],
                         "guards": experiment["guards"], "wait": metrics["wait"]}
    off, on = [reports[key]["groups"]["all"]["percent"] for key in ("off", "on")]
    comparable = None not in (off, on) and reports["off"]["input"] == reports["on"]["input"]
    gain = on - off if comparable else None
    safe = not any(any(r["guards"].values()) for r in reports.values())
    result = {"source": "synthetic", "passed": comparable and safe, "modes": reports, "gain_pp": gain,
              "hypothesis_supported": comparable and safe and gain >= stream["min_gain_pp"],
              "mix_control": mix_control(), "comparable": comparable}
    write(directory / "report.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--observe-until", type=int)
    args = parser.parse_args()
    try:
        report = run(args.directory, args.observe_until)
    except (ValueError, KeyError, OSError) as exc:
        report = {"passed": False, "error": str(exc)}
    print(encode(report))
    raise SystemExit(0 if report["passed"] else 1)
