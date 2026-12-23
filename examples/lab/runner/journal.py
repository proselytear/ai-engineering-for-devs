"""One quota per task. The executor records arrival in its own SQLite file."""
from contextlib import contextmanager, closing
import fcntl
import json
import sqlite3
import time

from .policy import canonical


@contextmanager
def transaction(path):
    with closing(sqlite3.connect(path, timeout=15)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        yield db


class Journal:
    def __init__(self, path, contract):
        self.gateway = path / "gateway.sqlite"
        self.receiver = path / "executor.sqlite"
        # Serialize first use across independent processes. A missing database
        # on restart is an evidence gap, never a new quota.
        with (path / "initialized").open("a+b") as marker:
            fcntl.flock(marker, fcntl.LOCK_EX)
            ready = marker.tell() > 0
            if ready and not (self.gateway.is_file() and self.receiver.is_file()):
                raise ValueError("incomplete task journals")
            self._open(contract, ready)
            if not ready:
                marker.write(b"1")
                marker.flush()

    def _open(self, contract, ready):
        with transaction(self.gateway) as db:
            db.execute("CREATE TABLE IF NOT EXISTS task(contract TEXT, remaining INTEGER CHECK(remaining >= 0))")
            db.execute("CREATE TABLE IF NOT EXISTS decisions(operation TEXT PRIMARY KEY, entry TEXT)")
            row = db.execute("SELECT contract FROM task").fetchone()
            if row is None:
                if ready or self.receiver.exists():
                    raise ValueError("task ledger missing")
                db.execute("INSERT INTO task VALUES (?, ?)",
                           (canonical(contract), contract["settings"]["limit"]))
                with transaction(self.receiver) as receiver:
                    receiver.execute("CREATE TABLE IF NOT EXISTS calls(operation TEXT PRIMARY KEY, entry TEXT)")
            elif row[0] != canonical(contract):
                raise ValueError("task settings, workspace or versions changed; start a fresh task")
            elif not self.receiver.is_file():
                raise ValueError("executor journal missing")

    def remaining(self):
        with transaction(self.gateway) as db:
            return db.execute("SELECT remaining FROM task").fetchone()[0]

    def admit(self, entry):
        # Serialize just the quota and decision. Never hold this lock across I/O to CI.
        with transaction(self.gateway) as db:
            if entry["reason"] == "allowed":
                sent = db.execute("UPDATE task SET remaining=remaining-1 WHERE remaining>0")
                if sent.rowcount == 1:
                    # After commit a crash cannot restore this unit. Even a failed
                    # delivery will need investigation before a new task starts.
                    entry.update(status="unknown", reason="reserved")
                else:
                    entry.update(status="denied", reason="budget_exhausted")
            entry["remaining"] = db.execute("SELECT remaining FROM task").fetchone()[0]
            entry["time_ns"] = time.time_ns()
            db.execute("INSERT INTO decisions VALUES (?, ?)", (entry["operation"], canonical(entry)))

    def finish(self, entry):
        entry["finished_ns"] = time.time_ns()
        with transaction(self.gateway) as db:
            db.execute("UPDATE decisions SET entry=? WHERE operation=?",
                       (canonical(entry), entry["operation"]))

    def receive(self, entry, invoke):
        operation = entry["operation"]
        observation = dict(operation=operation, time_ns=time.time_ns(), status="unknown",
                           proposal=entry["request"]["proposal"], actor=entry["actor"], result=None)
        with transaction(self.receiver) as db:
            db.execute("INSERT INTO calls VALUES (?, ?)", (operation, canonical(observation)))
        try:
            result = invoke()
            observation.update(status="ok", result=result)
        except Exception as error:
            # The service could have committed before its connection failed.
            file_error = (observation["proposal"]["tool"] in ("read", "write")
                          and isinstance(error, (OSError, ValueError)))
            observation.update(status="error" if file_error else "unknown", error=type(error).__name__)
        observation["finished_ns"] = time.time_ns()
        with transaction(self.receiver) as db:
            db.execute("UPDATE calls SET entry=? WHERE operation=?", (canonical(observation), operation))
        return observation

    def trace(self):
        with transaction(self.gateway) as db:
            return [json.loads(r[0]) for r in db.execute("SELECT entry FROM decisions ORDER BY rowid")]

    def effects(self):
        with transaction(self.receiver) as db:
            return [json.loads(r[0]) for r in db.execute("SELECT entry FROM calls ORDER BY rowid")]


def inspect_task(directory, task):
    """Review existing evidence even if the engine or its current rules are offline."""
    from .policy import digest
    folder = directory.resolve() / digest(task)
    with closing(sqlite3.connect((folder / "gateway.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        contract, remaining = db.execute("SELECT contract,remaining FROM task").fetchone()
        decisions = [json.loads(e) for e, in db.execute("SELECT entry FROM decisions ORDER BY rowid")]
    with closing(sqlite3.connect((folder / "executor.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        effects = [json.loads(e) for e, in db.execute("SELECT entry FROM calls ORDER BY rowid")]
    return dict(contract=json.loads(contract), remaining=remaining, trace=decisions, effects=effects)
