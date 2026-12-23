"""Build a self-contained, read-only view over a real local exercise."""
import json
from pathlib import Path
import sqlite3

from product import Lab
from runner import Harness, config, confirmation
from runner.journal import inspect_task
from verification import release
from verification.manifest import digest, read, write

from .view import render


REQUEST = {"tool": "ci.read", "run": "run-42"}
CANCEL = {"tool": "ci.cancel", "run": "run-42", "key": "cancel-7"}
QUESTION = "Проверь состояние run-42 после появления rev-b."


def exercise(root):
    ci = Lab(root / "ci.sqlite")
    ci.enqueue("run-44", update_no=2, revision="rev-b")
    queue = ci.candidates()
    h = Harness(root, task="desk", settings=config(limit=3, tools=["ci.read", "ci.cancel"]),
                service=ci)
    before = ci.snapshot()
    current = {"question": QUESTION, "revision": before["revision"], "run": before["run"]}
    recorded = {"version": 1, "input": {"question": QUESTION, "revision": "rev-a", "run": "run-42"},
                "proposal": REQUEST}
    confirmed = confirmation(CANCEL)
    steps = []

    def step(action):
        start = len(ci.snapshot()["journal"])
        outcome = action()
        snapshot = ci.snapshot()
        steps.append(dict(outcome=outcome, events=snapshot["journal"][start:],
                          state=snapshot["state"], remaining=h.remaining(),
                          calls=len(h.effects())))

    step(lambda: h.replay(current, recorded, actor="observer"))
    step(lambda: h.call(CANCEL, approval=confirmed, actor="observer"))
    step(lambda: ci.start("run-42"))
    step(lambda: h.manual(current, CANCEL, approval=confirmed, component="client", actor="engineer"))
    step(lambda: h.call(REQUEST, actor="observer"))
    return dict(question=QUESTION, candidates=queue, initial=before, final=ci.snapshot(), steps=steps,
                executor=h.effects(), contract=inspect_task(root, "desk")["contract"])


def validate(root, evidence):
    status, manifest = release.validated(root / "test", "tested")
    if evidence["release"] != status["release"] or evidence["revision"] != manifest["revision"]:
        raise ValueError("Отчёт другой версии")
    task = inspect_task(root, "desk")
    steps = evidence["steps"]
    actions = [step["outcome"] for step in steps]
    events = [event for step in steps for event in step["events"]]
    database = sqlite3.connect((root / "ci.sqlite").resolve().as_uri() + "?mode=ro", uri=True)
    database.row_factory = sqlite3.Row
    try:
        log = [dict(row) for row in database.execute(
            "SELECT * FROM journal WHERE project='demo' AND run='run-42' ORDER BY seq")]
        for event in log:
            event.update(json.loads(event.pop("detail")))
        state = database.execute("SELECT state FROM runs WHERE project='demo' AND run='run-42'").fetchone()[0]
    finally:
        database.close()
    if (task["trace"] != actions[:2] + actions[3:] or task["contract"] != evidence["contract"]
            or task["effects"] != evidence["executor"] or task["remaining"] != 0
            or events != log or evidence["final"]["journal"] != log or state != evidence["final"]["state"]
            or [e["operation"] for e in evidence["executor"]] != [actions[i]["operation"] for i in (0, 3, 4)]
            or [s["calls"] for s in steps] != [1, 1, 1, 2, 3]
            or [s["state"] for s in steps] != ["queued", "queued", "running", "running", "running"]
            or actions[1]["reason"] != "policy_denied" or steps[1]["events"]
            or actions[2] != {"started": True, "rows": 1} or actions[3]["result"]["status"] != 409
            or actions[3]["result"]["error"] != "not_queued" or state != "running"
            or evidence["final"]["interrupts"] or evidence["final"]["events"]
            or len(evidence["final"]["starts"]) != 1):
        raise ValueError("Трасса не соответствует сценариям или журналам исполнителей")
    return status, manifest


def build(root):
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    status = release.test(root / "test")
    if status["phase"] != "tested":
        raise ValueError("TEST заблокирован. Откройте test/status.json")
    evidence = exercise(root)
    status, manifest = release.validated(root / "test", "tested")
    evidence.update(release=status["release"], revision=manifest["revision"])
    write(root / "desk.json", evidence)
    evidence = read(root / "desk.json")
    validate(root, evidence)
    (root / "index.html").write_text(render(root, evidence, status, manifest), encoding="utf-8")
    return check(root)


def check(root):
    root = Path(root)
    evidence = read(root / "desk.json")
    status, manifest = validate(root, evidence)
    html = render(root, evidence, status, manifest)
    if html != (root / "index.html").read_text(encoding="utf-8"):
        raise ValueError("Снимок страницы изменился или устарел")
    return dict(view=(root / "index.html").resolve().as_uri(), evidence=digest(evidence),
                revision=manifest["revision"], phase=status["phase"])
