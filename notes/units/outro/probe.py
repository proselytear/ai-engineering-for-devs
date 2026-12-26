"""Запуск учебного Spring Boot на случайном локальном порту в отдельной копии."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
NOTES = HERE.parents[1]
WORK = NOTES / ".work" / "outro"


def snapshot(source, dest):
    """Только файлы приложения. Не переносим target, историю и результаты прошлых попыток."""
    dest.mkdir()
    for name in ("pom.xml", "mvnw", "mvnw.cmd", ".mvn", "src"):
        path = source / name
        if path.is_symlink() or not path.exists():
            raise ValueError(f"Проверьте исходник {path}")
        if path.is_dir():
            shutil.copytree(path, dest / name, symlinks=True)
        else:
            shutil.copy2(path, dest / name)
    if any(p.is_symlink() for p in dest.rglob("*")):
        raise ValueError("Для опыта нужна локальная копия без символических ссылок.")


def restore(stage, folder):
    # Отдельная временная копия внутри .work. Не даём git apply выйти к родительскому Git.
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        env = dict(os.environ, TMPDIR=tmp, TMP=tmp, TEMP=tmp, GIT_CEILING_DIRECTORIES=tmp)
        output = subprocess.run([sys.executable, "-B", "reference/restore.py", stage],
                                cwd=NOTES / "app", text=True, stdout=subprocess.PIPE,
                                env=env, timeout=60, check=True)
        path = Path(output.stdout.strip()).resolve()
        if path.parent != Path(tmp).resolve():
            raise ValueError("Проверьте путь контрольной копии.")
        snapshot(path, folder / "input")


def attach(source, dest):
    if (dest / source.name).exists():
        raise ValueError(f"В копии уже есть {source.name}. Используйте вход без дубликатов.")
    if not source.is_file() or source.is_symlink():
        raise ValueError(f"Нет файла {source}. Проверьте выбранный профиль.")
    shutil.copyfile(source, dest / source.name)


def maven(folder, log):
    wrapper = folder / ("mvnw.cmd" if os.name == "nt" else "mvnw")
    command = [str(wrapper), "-o", "-B", "test"]
    with log.open("wb") as stream:
        process = subprocess.Popen(command, cwd=folder, stdout=stream, stderr=subprocess.STDOUT,
                                   start_new_session=os.name != "nt")
        try:
            code = process.wait(timeout=180)
        finally:
            if process.poll() is None:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], timeout=10)
                else:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                process.wait(timeout=10)
    if code:
        raise ValueError("Не пройдена сборка или проверка. Смотрите maven.log и test/target. "
                         "Для первого запуска заранее загрузите зависимости в app.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["B", "C", "full"])
    base = parser.add_mutually_exclusive_group()
    base.add_argument("--app", type=Path, help="явно выбранный проект вместо app")
    base.add_argument("--reference", choices=["B", "C"], help="восстановить отдельный пример")
    parser.add_argument("--u04-example", action="store_true", help="вместо своего клиента взять пример У04")
    args = parser.parse_args()
    if args.u04_example and args.stage != "full":
        parser.error("--u04-example применяется в режиме full")
    WORK.mkdir(parents=True, exist_ok=True)
    job = Path(tempfile.mkdtemp(dir=WORK, prefix=args.stage + "-"))
    print("Каталог опыта:", job.relative_to(NOTES), flush=True)
    if args.reference:
        restore(args.reference, job)
    else:
        snapshot(args.app or NOTES / "app", job / "input")
    folder = job / "test"
    shutil.copytree(job / "input", folder)
    dest = folder / "src/test/java/notes"
    dest.mkdir(parents=True, exist_ok=True)
    attach(HERE / "java/FinalDeliveryTest.java", dest)
    required = {"A+B1"}
    if args.stage != "B":
        required.add("C1")
    if args.stage == "full":
        required.add("U04+C1")
        attach(HERE / "java/RepeatLimitTest.java", dest)
        client = NOTES / ".work/u04/local/src/main/java/notes"
        rule = client
        if args.u04_example:
            client, rule = HERE.parent / "u04/java", HERE.parent / "u04/example"
        elif not all((client / name).is_file() for name in ("SearchClient.java", "HintRule.java")):
            raise ValueError("Нет клиента У04 в .work/u04/local. Восстановите свою копию "
                             "или добавьте --u04-example для разбора образца.")
        main_java = folder / "src/main/java/notes"
        main_java.mkdir(parents=True, exist_ok=True)
        for root, name in ((client, "SearchClient.java"), (rule, "HintRule.java"),
                           (HERE / "java", "LimitedNotes.java")):
            attach(root / name, main_java)
    shutil.copyfile(HERE / "notes.json", folder / "outro-notes.json")
    (folder / "outro-stage.txt").write_text(args.stage, encoding="utf-8")
    files = [p for p in sorted(folder.rglob("*")) if p.is_file()]
    manifest = {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in files}
    info = dict(stage=args.stage, source=args.reference or "own",
                u04_example=args.u04_example, sha256=manifest)
    (job / "input.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    maven(folder, job / "maven.log")
    record = folder / "target/outro.jsonl"
    rows = [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]
    if {r["checked"] for r in rows if "checked" in r} != required:
        raise ValueError("Нет подтверждения всех проверок в текущем запуске.")
    for row in rows:
        if "hint" in row or ("sent" in row and "Map" in row["sent"] and len(row["ids"]) < 5):
            print(row)
    print("Пройдены:", ", ".join(sorted(required)), "| События:", record.relative_to(NOTES))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Проверка остановлена. {error}")
