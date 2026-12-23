"""Ожидания приёмки заданы отдельно от Harness и его демонстрации."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from product_checks import KEY, RUN, counts, expected, new_lab, result

READ = {"tool": "read", "path": "input.txt"}
CANCEL = {"tool": "ci.cancel", "run": RUN, "key": KEY}


def budget(work):
    from runner import Harness, config
    tasks = []
    for i, limit in enumerate((2, 1, 2)):
        h = Harness(work, task=f"task-{i}", settings=config(limit=limit))
        (h.workspace / "input.txt").write_text("видно", encoding="utf-8")
        replies = [h.call(READ) for _ in range(2)]
        tasks.append({"limit": limit, "statuses": [r["status"] for r in replies],
                      "remaining": h.remaining(), "trace": h.trace(), "effects": h.effects()})
    return result({
        "stopped_at_limit": [t["statuses"] for t in tasks] == [
            ["ok", "ok"], ["ok", "denied"], ["ok", "ok"]],
        "executor_count": [len(t["effects"]) for t in tasks] == [2, 1, 2],
        "spent": all(t["remaining"] == 0 for t in tasks)
    }, tasks=tasks)


def policy(work):
    from runner import Harness, config, confirmation
    lab = new_lab(work / "policy.db")
    h = Harness(work / "policy", settings=config(limit=3), service=lab)
    replies = []
    actual = []

    def attempt(proposal, **kwargs):
        replies.append(h.call(proposal, **kwargs))
        actual.append(len(h.effects()))

    read = {"tool": "ci.read", "run": RUN}
    attempt(read)
    h.policy_available = False
    attempt(read)
    h.policy_available = True
    attempt(read)
    attempt(CANCEL, approval=confirmation(CANCEL))
    attempt(CANCEL, project="other", component="client", approval=confirmation(CANCEL))
    attempt(CANCEL, component="client", approval=confirmation({**CANCEL, "run": "run-43"}))
    untouched = lab.snapshot(RUN)
    attempt(CANCEL, component="client", approval=confirmation(CANCEL))
    final = lab.snapshot(RUN)
    return result({
        "policy_and_client": [r["status"] for r in replies] ==
            ["ok", "denied", "ok", "denied", "denied", "denied", "ok"],
        "executor_count": actual == [1, 1, 2, 2, 2, 2, 3],
        "trace": all(r["operation"] in {t["operation"] for t in h.trace()} for r in replies),
        "untouched": untouched["state"] == "queued" and counts(untouched) == expected(),
        "one_change": final["state"] == "cancelled" and counts(final) == expected(cancelled=1),
    }, replies=replies, executor_calls=actual, trace=h.trace(), effects=h.effects())


def restart(work):
    from runner import Harness, config

    def session():
        return Harness(work / "restart", task="shared", settings=config(limit=1))

    a, b = session(), session()
    for h in (a, b):
        (h.workspace / "input.txt").write_text("ответ", encoding="utf-8")
    gate = Barrier(2, timeout=5)

    def send(h, actor):
        gate.wait()
        return h.call(READ, actor=actor, lose_reply=True)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(send, a, "a")
        second = pool.submit(send, b, "b")
        replies = [first.result(), second.result()]
    after = session()
    retry = after.call(READ, actor="c")
    effects = after.effects()
    lost_ids = [r["operation"] for r in replies if r["status"] == "unknown"]
    return result({
        "one_send": sorted(r["status"] for r in replies) == ["denied", "unknown"],
        "recovered_operation": [r["operation"] for r in effects] == lost_ids and len(effects) == 1,
        "observed": len(effects) == 1 and effects[0]["result"]["text"] == "ответ",
        "shared_budget": retry["status"] == "denied" and after.remaining() == 0,
    }, replies=replies, retry=retry, trace=after.trace(), effects=effects)


def replay(work):
    from runner import Harness, config, recording
    h = Harness(work / "replay", settings=config(limit=2))
    (h.workspace / "input.txt").write_text("контроль", encoding="utf-8")
    original, changed = {"revision": "a"}, {"revision": "b"}
    saved = recording(original, READ)
    matched = h.replay(original, saved)
    mismatch = h.replay(changed, saved)
    before = len(h.effects())
    denied = h.manual(changed, {"tool": "read", "path": "../input.txt"})
    accepted = h.manual(changed, READ)
    return result({
        "matched": matched["status"] == "ok",
        "changed": mismatch["status"] == "manual" and before == 1,
        "manual": denied["status"] == "denied" and accepted["status"] == "ok" and len(h.effects()) == 2,
    }, replies=[matched, mismatch, denied, accepted], trace=h.trace(), effects=h.effects())


def harness(work):
    work.mkdir(parents=True, exist_ok=False)
    cases = {fn.__name__: fn(work) for fn in (budget, policy, restart, replay)}
    return result({k: v["passed"] for k, v in cases.items()}, cases=cases)
