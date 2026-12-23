"""Две ступени учебной поставки. Синтетические задания не покидают каталог опыта."""
from .manifest import digest, inventory, probe, write
from .product_checks import WORKERS, result


def mismatches(wanted, actual):
    return [{"instance": name, "expected": wanted.get(name), "observed": actual.get(name)}
            for name in sorted(set(wanted) | set(actual)) if wanted.get(name) != actual.get(name)]


def composition(manifest, versions, api="v2"):
    return {"service": manifest["service"], "api": api,
            "configuration": digest({"service": manifest["service"], "api": api}),
            "workers": inventory(versions, manifest["binaries"])}


def sample(directory, manifest, label, instance, incident=False):
    bundle = directory / "bundle"
    db = directory / f"{label}.db"
    initial = probe(bundle, db, "init")
    events = [composition(manifest, initial["inventory"])]
    if incident:
        changed = probe(bundle, db, "deploy", instance=instance, version="old")
        events.append(composition(manifest, changed["after"]))
    observation = probe(bundle, db, "sample", instance=instance)
    observed = composition(manifest, observation["inventory"])
    difference = mismatches(manifest["workers"], observed["workers"])
    case = observation["sample"]
    return result({"C1": case["passed"], "composition": not difference},
                  assignment=label, instance=instance, before_and_after=events, actual=observed,
                  difference=difference, starts_after_cancel=case["counts"]["starts"], case=case)


def rollback(directory, manifest, waves):
    """Возвращаем API v1 в самих базах обеих ступеней. История запусков остаётся на месте."""
    checks = {}
    evidence = {}
    for wave in waves:
        name = wave["assignment"]
        audit = probe(directory / "bundle", directory / f"{name}.db", "rollback")
        audit["composition"] = composition(manifest, audit["inventory"], "v1")
        checks[name] = (audit["probe"] == 405 and audit["unchanged"] and audit["neighbour"] == "queued"
                        and audit["counts"] == wave["case"]["counts"]
                        and audit["composition"]["workers"] == manifest["workers"])
        audit["follow_up"] = ("inspect_started_job" if audit["counts"]["starts"] else "no_restart")
        evidence[name] = audit
    return result(checks, audit=evidence)


def rollout(directory, manifest, incident=False):
    waves = []
    for label, instance in zip(("canary", "full"), WORKERS, strict=True):
        wave = sample(directory, manifest, label, instance, incident and label == "full")
        waves.append(wave)
        if not wave["passed"]:
            break
    last = waves[-1]
    report = {"waves": waves, "stopped": not last["passed"], "incident": incident}
    if report["stopped"] or incident:
        report["rollback"] = rollback(directory, manifest, waves)
    if incident:
        starts = last["case"]["observation"]["starts"]
        old = manifest["binaries"]["old"]
        detected = (len(waves) == 2 and len(starts) == 1 and len(last["difference"]) == 1
                    and last["difference"][0]["observed"] == old
                    and last["difference"][0]["instance"] == starts[0]["instance"] == last["instance"]
                    and starts[0]["digest"] == old.removeprefix("sha256:")
                    and last["case"]["actions"]["start"]["rows"] == 0)
        report["passed"] = detected and report["stopped"] and report["rollback"]["passed"]
    else:
        report["passed"] = not report["stopped"]
    return report


def recover(directory, manifest, release, rollout_report):
    """Повтор инцидента на канарейке. Проверка состава выполняется до выдачи задания."""
    wave = rollout_report["waves"][-1]
    observed = wave["case"]["observation"]["starts"][0]
    feedback = {"source": "rollout.json#/waves/1/case/observation/starts/0",
                "release": release, "source_digest": digest(rollout_report), "rule": "C1",
                "project": "demo", "run": "run-42", "attempt": observed["attempt"],
                "instance": observed["instance"], "version": wave["difference"][0]["observed"],
                "access": "local", "scope": "synthetic", "expected": manifest["workers"]}
    write(directory / "feedback.json", feedback)
    bundle = directory / "bundle"
    db = directory / "regression.db"
    current = probe(bundle, db, "init")
    canary = WORKERS[0]
    changed = probe(bundle, db, "deploy", instance=canary, version="old")
    wrong = composition(manifest, changed["after"])
    alarms = mismatches(feedback["expected"], wrong["workers"])
    if not alarms:
        return result({"stopped_before_dispatch": False}, actual=wrong)
    restored = probe(bundle, db, "deploy", instance=canary, version="good")
    fixed = composition(manifest, restored["after"])
    clean = not mismatches(manifest["workers"], fixed["workers"])
    if not clean:
        return result({"no_false_alarm": False}, actual=fixed)
    final = probe(bundle, db, "sample", instance=canary)
    checks = {"initial": current["state"] == "queued" and current["inventory"] == changed["before"],
              "stopped_before_dispatch": len(alarms) == 1 and alarms[0]["instance"] == canary
                                         and alarms[0]["observed"] == feedback["version"],
              "no_false_alarm": clean, "C1": final["sample"]["passed"],
              "inventory": final["inventory"] == restored["after"]}
    return result(checks, alarms=alarms, wrong=wrong, repaired=fixed, sample=final["sample"],
                  starts_after_cancel={"incident": wave["starts_after_cancel"],
                                       "repaired": final["sample"]["counts"]["starts"]})
