"""Build an isolated reference copy without writing to the student's tree."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile


HERE = Path(__file__).resolve().parent
APP = HERE.parent
STAGES = ("START", "A", "B", "C")


def original(path, expected):
    def checked(data):
        data = data.replace(b"\r\n", b"\n")
        return data if hashlib.sha256(data).hexdigest() == expected else None

    local = APP / path
    if local.is_file():
        data = checked(local.read_bytes())
        if data is not None:
            return data
    # Find the trusted file in local Git history, even on a student's branch.
    history = subprocess.run(
        ["git", "log", "--format=%H", "--", path], cwd=APP, capture_output=True
    )
    for revision in history.stdout.decode().splitlines():
        result = subprocess.run(
            ["git", "show", f"{revision}:./{path}"], cwd=APP, capture_output=True
        )
        if result.returncode == 0:
            data = checked(result.stdout)
            if data is not None:
                return data
    raise SystemExit(f"Исходный файл {path} не найден. Запустите восстановление в чистом клоне.")


def restore(stage):
    entries = {}
    for line in (HERE / "start.sha256").read_text(encoding="utf-8").splitlines():
        checksum, path = line.split("  ", 1)
        if Path(path).is_absolute() or ".." in Path(path).parts:
            raise SystemExit("Недопустимый путь к исходному файлу")
        entries[path] = original(path, checksum)

    target = Path(tempfile.mkdtemp(prefix=f"notes-{stage}-"))
    for path, data in entries.items():
        dest = target / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data.replace(b"\n", b"\r\n") if path == "mvnw.cmd" else data)
    (target / "mvnw").chmod(0o755)
    # TMPDIR may be a folder inside a Git worktree. Only patch our new copy.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CEILING_DIRECTORIES"] = str(target.parent.resolve())
    for name in STAGES[1:STAGES.index(stage) + 1]:
        patch = HERE / (name.lower() + ".patch")
        command = ["git", "apply", "--whitespace=error", str(patch)]
        subprocess.run(command, cwd=target, env=env, check=True)
        subprocess.run(command + ["--reverse", "--check"], cwd=target, env=env, check=True)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=str.upper, choices=STAGES)
    print(restore(parser.parse_args().stage))
