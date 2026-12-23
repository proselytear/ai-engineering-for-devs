"""Два независимых автономных прогона учебного стенда из чистых каталогов."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import sqlite3
from statistics import median
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parent
# Нижние границы выявляют потерю целого файла тестов при упаковке.
MODULES = {"capstone": 3, "context_lab": 7, "coordination": 7, "desk": 4,
           "experiments": 5, "product": 16, "runner": 10, "specification": 6,
           "verification": 6, "workbench": 4}


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def test_suite():
    """Выполняется внутри копии. Любой пропуск, ожидаемый сбой или ошибка прерывает проверку."""
    suite = unittest.defaultTestLoader.discover(str(ROOT), pattern="test*.py")

    def cases(group):
        for item in group:
            if isinstance(item, unittest.TestSuite):
                yield from cases(item)
            else:
                yield item.id()

    names = sorted(cases(suite))
    counts = Counter(name.split(".")[0] for name in names)
    require(len(names) == len(set(names)), "Повторяются идентификаторы тестов")
    for package, minimum in MODULES.items():
        require(counts[package] >= minimum, f"{package}: найдено {counts[package]}, ожидалось от {minimum}")
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    require(result.wasSuccessful() and not result.skipped and not result.expectedFailures
            and result.testsRun == len(names), f"Неполная проверка, пропущено {len(result.skipped)}")
    return {"count": result.testsRun, "modules": counts, "cases": sha(names), "skipped": 0}


def copy_sources(target):
    target.mkdir()
    for package in MODULES:
        source = ROOT / package
        require(source.is_dir() and not source.is_symlink(), f"Отсутствует пакет {package}")
        for path in source.rglob("*"):
            relative = path.relative_to(ROOT)
            if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
                continue
            require(not path.is_symlink(), f"Неожиданная ссылка {relative}")
            if path.is_file() and path.suffix not in (".pyc", ".pyo"):
                destination = target / relative
                destination.parent.mkdir(exist_ok=True, parents=True)
                shutil.copyfile(path, destination)
    for filename in ("check.py", "README.md"):
        shutil.copyfile(ROOT / filename, target / filename)


def inventory(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


# Дополнительный контроль Python CLI и тестов. Это не системное отключение сети.
NETWORK_GUARD = """
import os, socket, sys
def local_only(event, args):
    if ((event == 'socket.__new__' and args[1] in (socket.AF_INET, socket.AF_INET6))
            or event in {'socket.getaddrinfo', 'socket.gethostbyname', 'socket.gethostbyaddr'}):
        with open(os.environ['LAB_NETWORK_LOG'], 'a', encoding='utf-8') as log:
            log.write(event + '\\n')
        raise PermissionError('В автономном прогоне сетевой запрос запрещён')
sys.addaudithook(local_only)
os.environ['LAB_NETWORK_GUARD'] = 'active'
"""


def reference(lab):
    """Пересчитать свидетельства из записей автора. Подключения здесь не запускаются."""
    profile = read(lab / "workbench/profile.json")
    trace = read(lab / "workbench/trace.json")
    rows = profile["runs"]
    proposal = {"tool": "ci.read", "run": "run-42"}
    require(len(rows) == 7 and all(row["correct"] == (row["proposal"] == proposal)
                                  and 0 < row["first_ms"] <= row["client_ms"] for row in rows),
            "Неполная запись измерения инференса")
    medians = {}
    for repeats in (0, 180):
        group = [r["first_ms"] for r in rows[1:] if r["repeats"] == repeats]
        require(len(group) == 3, "Неполный набор повторов")
        medians[str(repeats)] = median(group)
    require(medians == profile["median_first_ms"], "Медианы в записи не совпали")
    steps = trace["trace"]
    require(trace["response"]["proposal"] == proposal and not trace["automatic_cancel"]
            and trace["invocations"] == len(steps) == 2 and trace["memory"]["readback"]
            and [r["result"]["state"] for r in steps] == [trace["before"]["state"],
                trace["after"]["state"]] == ["queued", "running"]
            and all(r["request"]["proposal"] == proposal and r["status"] == "ok" for r in steps),
            "Не удалось связать чтения в сохранённой трассе")
    return {"source": "author_recording", "median_first_ms": medians, "reads": len(steps)}


def commands(lab, out, env):
    called = []

    def invoke(module, *args, code=0):
        cmd = [sys.executable, "-B", "-m", module, *map(str, args)]
        process = subprocess.run(cmd, cwd=lab, env=env, encoding="utf-8", capture_output=True, timeout=150)
        label = " ".join(cmd[2:]).replace(str(out), "WORK")
        require(process.returncode == code,
                f"{label} вернула {process.returncode} вместо {code}\n"
                f"{process.stderr[-2400:]}\n{process.stdout[-800:]}")
        called.append({"command": label, "exit": process.returncode})
        return json.loads(process.stdout)

    suite = invoke("check", "--suite")
    recordings = reference(lab)
    context = invoke("context_lab", "demo", out / "context")
    require(context["live_reads"] == 2 and context["same_view"], "Расхождение чтений по MCP")
    require(not invoke("context_lab", "search", "--no-policy")["hits"], "Доступ при отключённой политике")
    draft = invoke("specification", "check", "--before", code=1)
    fixed = invoke("specification", "check")
    require([i["case"] for i in draft["issues"]] == ["C2", "C2", "C3", "C3"]
            and fixed["passed"], "Не обнаружены дефекты черновика")

    product = {}
    for case in ("C1", "C2", "C3"):
        response = invoke("product", "--db", out / (case + ".db"), "demo", case)
        state = response["snapshot"]
        product[case] = [state["state"], len(state["starts"]), len(state["events"]), len(state["outbox"])]
        if case == "C3":
            require(response["first"] == response["retry"]["confirmation_id"], "Смена подтверждения C3")
    require(product == {"C1": ["cancelled", 0, 1, 1], "C2": ["running", 1, 0, 0],
                        "C3": ["cancelled", 0, 1, 1]}, "Нарушена спецификация службы")
    invoke("product", "--db", out / "C3.db", "deliver", "--lose-ack", code=2)
    invoke("product", "--db", out / "C3.db", "deliver")
    after = invoke("product", "--db", out / "C3.db", "snapshot")
    require(len(after["deliveries"]) == 2 and len(after["notifications"]) == 1, "Дубликат уведомления")
    runner = invoke("runner", "demo", out / "runner")
    budget = [row["sends"] for row in runner["budgets"]]
    require(budget == [2, 1, 2] and runner["after_restart"] == "budget_exhausted"
            and runner["policy"]["executor_counts"][:3] == [1, 1, 2], "Ошибка квоты или отключения политики")
    replay = ["step", out / "replay"]
    invoke("runner", *replay, "runner/examples/input.json")
    mismatch = invoke("runner", *replay, "runner/examples/changed.json", code=2)
    invoke("runner", *replay, "runner/examples/changed.json", "--manual", "runner/examples/manual.json")
    trace = invoke("runner", "trace", out / "replay", "replay")
    require(mismatch["difference"] == "$.source" and len(trace["effects"]) == 2, "Смена источника пропущена")

    desk = invoke("desk", out / "desk")
    require(desk == invoke("desk", out / "desk", "--check") and desk["phase"] == "tested",
            "Просмотрщик показывает другой прогон")
    team = invoke("coordination", "demo", out / "team")
    require(team["synthetic"]["comparable"] and not team["rejected"]["comparable"]
            and len(team["observed"]) == 3 and all(item["passed"] and not item["stale_accepted"]
            for item in team["observed"].values()), "Некорректное сравнение групп")

    test = invoke("verification", "test", out / "test")
    require(test["phase"] == "tested" and test["controls"], "Нет независимой приёмки")
    blocked = invoke("verification", "rollout", out / "test", code=1)
    require("error" in blocked and not (out / "test" / "canary.db").exists(), "Выпуск без решения")
    controls = read(out / "test" / "controls.json")
    reasons = {name: controls[name]["failed"] for name in ("old", "duplicate")}
    require(reasons == {"old": ["C1"], "duplicate": ["C3"]}, "Дефектная версия прошла TEST")

    flow = invoke("workbench.flow", out / "flow")
    require(flow["passed"] and flow["hypothesis_supported"], "Парный опыт неполон")
    sealed = invoke("experiments", "train", out / "train", "--prepare")
    train = invoke("experiments", "score", out / "train")
    review = invoke("experiments", "review", out / "review")
    incident = invoke("experiments", "incident", out / "incident")
    require(sealed["model"] == train["model"] and all(r["passed"] for r in (train, review, incident)),
            "Не пройден опыт М19–М21")
    invoke("capstone", "init", out / "capstone")
    broken = invoke("capstone", "check", out / "capstone", "broken", code=1)
    require(broken["phase"] == "blocked" and broken["test"] == "tested"
            and "operation" in broken["failed"], "Проверка не отклонила лишние права ревизора")
    facts = {"tests": suite, "commands": called, "product": product, "controls": reasons,
             "recordings": recordings,
             "attempts": len(after["deliveries"]), "notifications": len(after["notifications"]),
             "context": context, "budget": budget, "revision": desk["revision"],
             "flow": flow, "coordination": team["synthetic"], "experiments": {
                 "model": train["model"], "quality": train["quality"], "review": review["decision"],
                 "incident": incident["runs"]["run-42"]["conclusion"]}, "capstone": broken["failed"]}
    return facts, test["release"]


def attempt():
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="ci-course-") as directory:
        root = Path(directory).resolve()
        lab, out = root / "lab", root / "results"
        copy_sources(lab)
        files = inventory(lab)
        for folder in (out, root / "home", root / "tmp", root / "guard"):
            folder.mkdir(mode=0o700)
        (root / "guard/sitecustomize.py").write_text(NETWORK_GUARD, encoding="utf-8")
        network = root / "network.log"
        env = dict(PATH=os.environ["PATH"], HOME=str(root / "home"), TMPDIR=str(root / "tmp"),
                   PYTHONNOUSERSITE="1", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
                   PYTHONPATH=str(root / "guard"), LAB_NETWORK_LOG=str(network))
        facts, release = commands(lab, out, env)
        require(not network.exists(), "Во время проверки зафиксирована попытка сетевого запроса")
        require(inventory(lab) == files, "Во время проверки изменился комплект исходников")
        return {"release": release, "source": sha(files), "files": len(files), "facts": facts,
                "elapsed_s": round(time.monotonic() - start, 2),
                "output_bytes": sum(p.stat().st_size for p in out.rglob("*") if p.is_file())}


def verify():
    require(sys.version_info >= (3, 11) and os.name == "posix", "Нужны Python 3.11+ и POSIX")
    require(shutil.which("git"), "Для локальных рабочих деревьев нужен Git в PATH")
    git = subprocess.check_output(["git", "--version"], encoding="utf-8", timeout=10).strip()
    first, second = attempt(), attempt()
    require(first["source"] == second["source"], "Между повторами изменились исходники")
    require(first["release"] != second["release"], "Повторно использован тот же отчёт")
    require(first["facts"] == second["facts"], "Наблюдаемые результаты разошлись")
    return {"passed": True, "profile": "offline", "system": platform.system(),
            "machine": platform.machine(), "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version, "git": git, "source": first["source"], "files": first["files"],
            "runs": [{k: run[k] for k in ("release", "elapsed_s", "output_bytes")}
                     for run in (first, second)], "facts": first["facts"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, help="Сохранить результат в новый JSON-файл")
    parser.add_argument("--suite", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        if args.report and args.report.exists():
            raise ValueError("Для отчёта нужен новый файл")
        if args.suite:
            require(os.environ.get("LAB_NETWORK_GUARD") == "active", "Контроль сети не загрузился")
            result = test_suite()
        else:
            result = verify()
        if args.report:
            with args.report.open("x", encoding="utf-8") as file:
                json.dump(result, file, ensure_ascii=False, indent=2)
                file.write("\n")
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as error:
        print(json.dumps({"passed": False, "error": str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
