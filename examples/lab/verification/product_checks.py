"""Проверки через публичные операции Lab. Базы и реализацию Lab проверяющий не читает."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

RUN = "run-42"
KEY = "cancel-7"
WORKERS = ("worker-1", "worker-2")


def race(paused, winner):
    """Только барьер задаёт порядок. Таймаут ограничивает зависание проверки."""
    from product import Gate
    gate = Gate()
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(paused, gate)
        try:
            if not gate.wait(timeout=5):
                raise TimeoutError("Не достигнута контрольная точка queued")
            first = winner()
        finally:
            gate.release()
        return first, running.result(timeout=5)


def lost(request):
    try:
        request()
    except ConnectionError:
        return True
    return False


def counts(state):
    return {k: len(state[k]) for k in (
        "starts", "interrupts", "events", "outbox", "deliveries", "notifications", "confirmations"
    )}


def expected(*, started=0, cancelled=0, delivered=0, attempts=0):
    return dict(starts=started, interrupts=0, events=cancelled, outbox=cancelled,
                deliveries=attempts, notifications=delivered, confirmations=cancelled)


def receipt(state):
    records = state["confirmations"]
    return records[0]["confirmation_id"] if len(records) == 1 else None


def one_event(state):
    records = state["events"] + state["outbox"] + state["deliveries"] + state["notifications"]
    return bool(records and records[0].get("event_id")) and len({r.get("event_id") for r in records}) == 1


def result(checks, **evidence):
    return {"passed": all(checks.values()), "failed": [k for k, v in checks.items() if not v],
            "checks": checks, **evidence}


def scenario(lab, case, instance="worker-1"):
    before = lab.snapshot(RUN)
    neighbour = lab.snapshot("run-43")
    checks = {"initial": before["state"] == "queued" and before["queued"] and counts(before) == expected()}
    actions = {}
    if case == "C1":
        actions["cancel"], actions["start"] = race(
            lambda gate: lab.start(RUN, instance=instance, gate=gate),
            lambda: lab.cancel(RUN, KEY),
        )
        checks["no_start"] = actions["start"]["rows"] == 0 and not actions["start"]["started"]
    elif case == "C2":
        actions["start"], actions["cancel"] = race(
            lambda gate: lab.cancel(RUN, KEY, gate=gate),
            lambda: lab.start(RUN, instance=instance),
        )
        checks["start_won"] = actions["start"]["rows"] == 1 and actions["start"]["started"]
        checks["refused"] = actions["cancel"]["status"] == 409
    elif case == "C3":
        checks["reply_lost"] = lost(lambda: lab.cancel(RUN, KEY, lose_reply=True))
        first = lab.snapshot(RUN)
        actions["saved"] = receipt(first)
        checks["committed"] = bool(receipt(first)) and counts(first) == expected(cancelled=1)
        actions["unauthorized"] = lab.cancel(RUN, KEY, caller="agent")
        checks["reauthorized"] = actions["unauthorized"]["status"] == 403
        actions["cancel"] = lab.cancel(RUN, KEY)
        checks["same_confirmation"] = actions["cancel"].get("confirmation_id") == receipt(first)
        actions["other_key"] = lab.cancel(RUN, "cancel-8")
        checks["other_key_refused"] = actions["other_key"]["status"] == 409
    elif case == "delivery":
        actions["cancel"] = lab.cancel(RUN, KEY)
        checks["ack_lost"] = lost(lambda: lab.deliver(lose_ack=True))
        after_loss = lab.snapshot(RUN)
        actions["before_retry"] = counts(after_loss)
        checks["received_once"] = counts(after_loss) == expected(cancelled=1, attempts=1, delivered=1)
    else:
        raise ValueError(f"Неизвестный сценарий {case}")

    committed = lab.snapshot(RUN)
    if case == "C2":
        checks["running"] = committed["state"] == "running" and not committed["queued"]
        checks["effects"] = counts(committed) == expected(started=1)
    else:
        checks["confirmed"] = (actions["cancel"]["status"] == 200 and bool(receipt(committed))
                               and actions["cancel"].get("confirmation_id") == receipt(committed))
        checks["removed"] = committed["state"] == "cancelled" and not committed["queued"]
        checks["one_outbox"] = len(committed["outbox"]) == 1
        lab.deliver()
    final = lab.snapshot(RUN)
    if case != "C2":
        checks["effects"] = counts(final) == expected(
            cancelled=1, delivered=1, attempts=2 if case == "delivery" else 1)
        checks["same_event"] = one_event(final)
        checks["sent"] = all(item["status"] == "sent" for item in final["outbox"])
    checks["neighbour"] = lab.snapshot("run-43") == neighbour
    return result(checks, project="demo", run=RUN, key=KEY, instance=instance, actions=actions,
                  counts=counts(final), observation=final)


def new_lab(db, variant="good"):
    from product import Lab
    lab = Lab(db, variant="duplicate" if variant == "duplicate" else "good")
    if variant == "old":
        lab.deploy(WORKERS[0], "old")
    return lab


def suite(work, variant):
    work.mkdir(parents=True, exist_ok=False)
    cases = {}
    inventory = {}
    plan = [("C1", WORKERS[0]), ("C1", WORKERS[1]), ("C2", WORKERS[0]),
            ("C3", WORKERS[0]), ("delivery", WORKERS[0])]
    for case, instance in plan:
        name = f"{case}-{instance}" if instance != WORKERS[0] else case
        lab = new_lab(work / f"{name}.db", variant)
        inventory[name] = lab.inventory()
        cases[name] = scenario(lab, case, instance)
    wanted = {w: "good" for w in WORKERS}
    if variant == "old":
        wanted[WORKERS[0]] = "old"
    checks = {name: case["passed"] for name, case in cases.items()}
    checks["inventory"] = all(v == wanted for v in inventory.values())
    return result(checks, variant=variant, inventory=inventory, cases=cases)


def evaluate(artifact_dir, work_dir, variant="good"):
    """Запустить отдельный интерпретатор с указанным комплектом продукта."""
    from .manifest import probe
    return probe(Path(artifact_dir), Path(work_dir), "suite", variant=variant)
