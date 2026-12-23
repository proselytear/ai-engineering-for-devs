"""One private Git repository per cohort. No generated source is executed."""
import ast
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from threading import Barrier
from time import perf_counter_ns

from runner import Harness, config, confirmation

ROOT = Path(__file__).resolve().parent
TARGETS = {"author": "preview.py", "reviewer": "checks.json"}
GRAPH = {
    "baseline": [],
    "author": ["baseline"],
    "reviewer": ["baseline"],
    "integrate": ["author", "reviewer"],
    "review": ["integrate"],
    "late_edit": ["review"],
    "repeat_review": ["late_edit"],
    "repair": ["repeat_review"],
    "final_review": ["repair"],
}
EXPECTED = [["queued", True, True], ["queued", False, False],
            ["running", True, False], ["cancelled", True, False]]


def load(file):
    return json.loads((ROOT / file).read_text(encoding="utf-8"))


def git(path, *args):
    # Ignore inherited repository paths, credentials, hooks, user configuration
    # and signing. A deterministic identity and date make the commits comparable.
    env = {"PATH": os.environ["PATH"], "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0"}
    for kind in ("AUTHOR", "COMMITTER"):
        env.update({f"GIT_{kind}_NAME": "Lab", f"GIT_{kind}_EMAIL": "lab@example.invalid",
                    f"GIT_{kind}_DATE": "2025-01-01T00:00:00Z"})
    command = ["git", "-c", f"core.hooksPath={os.devnull}", "-c", "commit.gpgsign=false",
               "-c", "gc.auto=0", *args]
    result = subprocess.run(command, cwd=path, env=env, text=True, capture_output=True, timeout=30)
    if result.returncode:
        raise RuntimeError(result.stderr.strip())
    return result.stdout.strip()


def commit(tree, file, text, label):
    (tree / file).write_text(text, encoding="utf-8")
    git(tree, "add", "--", file)
    git(tree, "commit", "-m", label)
    return git(tree, "rev-parse", "HEAD")


def fork(repo, name, revision):
    path = repo.parent / name
    git(repo, "worktree", "add", "--detach", str(path.resolve()), revision)
    return path


def remember(directory, role, revision, observation):
    connection = sqlite3.connect(directory / f"{role}.sqlite")
    try:
        with connection:
            connection.execute("CREATE TABLE IF NOT EXISTS notes(revision TEXT, observation TEXT)")
            connection.execute("INSERT INTO notes VALUES(?, ?)", (revision, observation))
    finally:
        connection.close()


def evaluate(node, state, right):
    """Interpret only the three expression forms used by the exercise."""
    if isinstance(node, ast.Name) and node.id == "has_right":
        return right
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.And):
        results = [evaluate(term, state, right) for term in node.values]
        return all(results)
    if (isinstance(node, ast.Compare) and isinstance(node.left, ast.Name)
            and node.left.id == "state" and len(node.ops) == 1
            and isinstance(node.comparators[0], ast.Constant)
            and node.comparators[0].value == "queued" and isinstance(node.ops[0], ast.Eq)):
        return state == "queued"
    if (isinstance(node, ast.Compare) and isinstance(node.left, ast.Name)
            and node.left.id == "state" and len(node.ops) == 1
            and isinstance(node.comparators[0], ast.Constant)
            and node.comparators[0].value == "running" and isinstance(node.ops[0], ast.NotEq)):
        return state != "running"
    raise ValueError("Выражение вне учебного подмножества")


def inspect_source(source):
    parsed = ast.parse(source)
    model = ast.parse("def may_request(state, has_right):\n    return has_right\n")
    if len(parsed.body) != 1 or not isinstance(parsed.body[0], ast.FunctionDef):
        raise ValueError("Допустима только одна функция")
    fn = parsed.body[0]
    if len(fn.body) != 1 or not isinstance(fn.body[0], ast.Return):
        raise ValueError("В функции ожидается один return")
    expression = fn.body[0].value
    fn.body[0].value = model.body[0].body[0].value
    if ast.dump(parsed) != ast.dump(model):
        raise ValueError("Изменился контракт функции")
    return [dict(state=state, right=right, expected=expected,
                 observed=evaluate(expression, state, right)) for state, right, expected in EXPECTED]


def snapshot(tree):
    return {"revision": git(tree, "rev-parse", "HEAD"), "tree": git(tree, "rev-parse", "HEAD^{tree}"),
            "clean": not git(tree, "status", "--porcelain", "--untracked-files=all")}


def review(tree, criterion):
    before = snapshot(tree)
    checks = json.loads((tree / "checks.json").read_text(encoding="utf-8"))
    results = inspect_source((tree / "preview.py").read_text(encoding="utf-8"))
    passed = (before["clean"] and before == snapshot(tree)
              and json.dumps(checks) == json.dumps(EXPECTED)
              and all(case["observed"] == case["expected"] for case in results))
    return dict(target=before, criterion=criterion, reviewer="reviewer", results=results, passed=passed)


def accepts(tree, report, criterion):
    current = snapshot(tree)
    return (report["passed"] is True and report["reviewer"] == "reviewer"
            and report["target"] == current and current["clean"]
            and report["criterion"] == criterion)


def run(directory, mode):
    if mode not in ("manual", "one", "two"):
        raise ValueError("Неизвестный режим")
    directory.mkdir(mode=0o700)
    repo = directory / "base"
    records = load("records.json")
    criterion = records["criterion"]
    settings = config(write=True, limit=2, tools=["write"])
    started = perf_counter_ns()
    events = {}

    def stage(name, function, *args):
        if any(dependency not in events for dependency in GRAPH[name]):
            raise RuntimeError("Нарушена зависимость работ")
        start = perf_counter_ns() - started
        value = function(*args)
        events[name] = dict(start_ns=start, end_ns=perf_counter_ns() - started)
        return value

    def baseline():
        repo.mkdir()
        git(repo, "init", "--template=", "-b", "main")
        revision = commit(repo, "preview.py", records["base"], "base")
        trees = {role: fork(repo, role, revision) for role in TARGETS}
        return revision, trees

    base, trees = stage("baseline", baseline)
    gateway = Harness(directory, task="shared", settings=settings)
    barrier = Barrier(2, timeout=15) if mode == "two" else None

    def produce(role):
        tree = trees[role]
        target = TARGETS[role]
        current = dict(source=(tree / "preview.py").read_text(encoding="utf-8"),
                       target=target, criterion=criterion)
        record = records["records"][role]
        proposal = record["proposal"]
        if proposal["path"] != target or proposal["tool"] != "write":
            raise ValueError("Попытка изменить чужой файл")
        # The operator approves the fixture for this specific path and content.
        args = dict(actor=role, approval=confirmation(proposal))
        if barrier:
            barrier.wait()
        if mode == "two" or (mode == "one" and role == "author"):
            result = gateway.replay(current, record, **args)
        else:
            result = gateway.manual(current, proposal, component="client", **args)
        if result["status"] != "ok":
            raise RuntimeError(result["reason"])
        patch = (gateway.workspace / target).read_text(encoding="utf-8")
        revision = commit(tree, target, patch, role)
        remember(directory, role, revision, result["operation"])
        return dict(operation=result["operation"], source=result["source"], revision=revision)

    if barrier:
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = {role: pool.submit(stage, role, produce, role) for role in TARGETS}
            contributions = {role: job.result() for role, job in jobs.items()}
    else:
        contributions = {role: stage(role, produce, role) for role in TARGETS}

    def integrate():
        tree = fork(repo, "combined", contributions["author"]["revision"])
        git(tree, "merge", "--no-ff", "-m", "integrate", contributions["reviewer"]["revision"])
        return tree

    combined = stage("integrate", integrate)

    def verify(name):
        revision = git(combined, "rev-parse", "HEAD")
        copy = fork(repo, name, revision)
        report = review(copy, criterion)
        remember(directory, "reviewer", revision, "pass" if report["passed"] else "reject")
        return report

    first = stage("review", verify, "first")
    initial = accepts(combined, first, criterion)
    late = "def may_request(state, has_right):\n    return has_right and state != 'running'\n"
    stage("late_edit", commit, combined, "preview.py", late, "late change")
    stale = accepts(combined, first, criterion)
    failed = stage("repeat_review", verify, "repeated")
    repaired = "def may_request(state, has_right):\n    return state == 'queued' and has_right\n"
    stage("repair", commit, combined, "preview.py", repaired, "repair")
    final = stage("final_review", verify, "final")
    passed = initial and not stale and not failed["passed"] and accepts(combined, final, criterion)
    contract = dict(base=base, criterion=criterion, settings=settings,
                    fixture_sha256=sha256((ROOT / "records.json").read_bytes()).hexdigest(),
                    final_revision=final["target"]["revision"])
    return dict(mode=mode, contract=contract, graph=GRAPH, intervals=events,
                elapsed_ns=perf_counter_ns() - started, contributions=contributions,
                initial=first, stale_accepted=stale, defect=failed, final=final,
                trace=gateway.trace(), effects=gateway.effects(), passed=passed)
