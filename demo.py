"""Run a small reproducible CI experiment in a disposable repository."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parent


def experiment(folder):
    def run(*cmd, request=None):
        data = json.dumps(request) if request is not None else None
        result = subprocess.run(cmd, cwd=folder, input=data, text=True,
                                stdout=subprocess.PIPE, check=True, timeout=90)
        return result.stdout

    def python(*args, request=None):
        return run(sys.executable, "-B", *args, request=request)

    def api(module, **request):
        return json.loads(python(module, request=request))

    def check(ok, message):
        if not ok:
            raise RuntimeError(message)
        print("✓", message, flush=True)

    run("git", "init", "-q", "-b", "main")
    run("git", "add", "--", ".")
    run("git", "-c", "user.name=CI Demo", "-c", "user.email=demo@example.invalid",
        "-c", "commit.gpgsign=false", "commit", "-qm", "Учебная очередь CI")
    python("dev.py", "doctor")
    python("smoke.py")
    python("setup_ci.py")
    python("queue_test.py")
    rows = api("m01.py", op="list")["rows"]
    check(len(rows) == 5 and sum(r["state"] == "queued" for r in rows) == 4,
          "В очереди четыре задания, одна сборка завершена.")
    ambiguous = api("m03.py", op="agent", revision="r2")
    check(ambiguous["stop"] == "clarify" and ambiguous["calls"] == 1,
          "Для r2 нашлись две сборки. Агент по правилам запросил уточнение.")
    result = api("m18.py", op="test")
    check(result["passed"] and result["same_receipt"] and
          result["cases"] == {"C1": ["cancelled", 0, 1, 200],
                              "C2": ["running", 1, 0, 409],
                              "C3": ["cancelled", 0, 1, 200]},
          "Отмена и захват согласованы. Повтор вернул ту же квитанцию.")
    pilot = api("m23.py", op="pilot", attempt="demo")
    check(pilot["ok"] and pilot["observation"] == {"state": "queued", "changed": 0},
          "Во время паузы сборка осталась в очереди.")
    broken = api("delivery/change_test.py", target="delivery/mutant.py", nonce="control")
    check(not broken["passed"] and broken["observation"]["changed"] == 1,
          "Тот же тест обнаружил ошибку в намеренно испорченной версии.")


def main():
    if sys.version_info < (3, 11) or not shutil.which("git"):
        sys.exit("Установите Git и Python 3.11 или новее.")
    with tempfile.TemporaryDirectory(prefix="ci-demo-") as tmp:
        folder = Path(tmp) / "CI example"
        shutil.copytree(ROOT / "reference", folder, ignore=shutil.ignore_patterns(
            ".git", "var", ".venv", ".env*", "*.pyc", "__pycache__", "team.json"))
        experiment(folder)


if __name__ == "__main__":
    main()
