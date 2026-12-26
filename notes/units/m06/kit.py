"""Механическая часть работы с шаблонами Spec Kit. Не вызывает LLM."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

NOTES = Path(__file__).resolve().parents[2]
WORK = NOTES / ".work/m06"
KIT = WORK / "kit"
FEATURE = "specs/001-note-title"
DOCS = KIT / FEATURE
SCRIPTS = KIT / ".specify/scripts/python"


def run(argv, cwd):
    # Не передаём выбор фичи из чужого проекта, настройки Git и ключи.
    env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "WINDIR", "PATHEXT", "LANG")
           if k in os.environ}
    env.update(HOME=str(WORK), USERPROFILE=str(WORK), GIT_CONFIG_NOSYSTEM="1",
               GIT_CEILING_DIRECTORIES=str(WORK), PYTHONDONTWRITEBYTECODE="1",
               PYTHONUTF8="1", NO_COLOR="1")
    result = subprocess.run(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, encoding="utf-8", timeout=30)
    if result.returncode:
        raise ValueError(result.stderr.strip() or result.stdout.strip() or "Ошибка Specify")
    return result.stdout.strip()


def init():
    if KIT.exists():
        raise ValueError("kit уже есть. Продолжайте с созданными файлами. Повторный init отменён.")
    local = WORK / ("venv/Scripts/specify.exe" if os.name == "nt" else "venv/bin/specify")
    cli = str(local) if local.is_file() else shutil.which("specify")
    if not cli or run([cli, "--version"], WORK) != "specify 1.1.1":
        raise ValueError("Нужен specify 1.1.1. См. KIT.md. Ничего не установлено.")
    run([cli, "init", "kit", "--integration", "generic",
         "--integration-options=--commands-dir commands", "--script", "py",
         "--non-interactive"], WORK)
    for name in ("constitution", "specify", "clarify", "plan", "tasks", "analyze"):
        if not (KIT / "commands" / f"speckit.{name}.md").is_file():
            raise ValueError(f"Не найдена инструкция {name}. Проверьте комплект Spec Kit.")
    for name in ("app/pom.xml", "app/src/main/java/notes/NotesController.java"):
        source, copy = NOTES / name, KIT / name
        if source.resolve() != source:
            raise ValueError(f"Ожидался обычный файл {name}.")
        copy.parent.mkdir(parents=True, exist_ok=True)
        with copy.open("xb") as target:
            target.write(source.read_bytes())
    print("Spec Kit 1.1.1, generic, py. Учебная копия .work/m06/kit, только pom.xml и контроллер.")
    print("Начните с commands/speckit.constitution.md и .specify/memory/constitution.md.")


def stage(name):
    def execute(script, *args):
        path = SCRIPTS / f"{script}.py"
        if path.resolve() != path or not path.is_file():
            raise ValueError("Не найден штатный сценарий в kit. Проверьте этап init.")
        return json.loads(run([sys.executable, "-B", str(path), "--json", *args], KIT))

    target = {"specify": "spec.md", "plan": "plan.md", "tasks": "tasks.md"}.get(name)
    if target and (DOCS / target).exists():
        raise ValueError(f"{target} уже есть. Продолжайте с ним, замена отменена.")
    if name == "specify":
        if (KIT / "specs").exists() or (KIT / ".specify/feature.json").exists():
            raise ValueError("Каталог изменений уже создан. Проверьте .specify/feature.json.")
        execute("create_new_feature", "--short-name", "note-title", "Review note title")
    else:
        active = json.loads((KIT / ".specify/feature.json").read_text(encoding="utf-8"))
        if active.get("feature_directory") != FEATURE or DOCS.resolve() != DOCS:
            raise ValueError(f"Ожидался каталог {FEATURE}. Проверьте выбор изменения.")
        if name == "plan":
            execute("setup_plan")
        if name == "tasks":
            result = execute("setup_tasks")
            with (DOCS / target).open("x", encoding="utf-8") as file:
                file.write(result["TASKS_TEMPLATE_CONTENT"])
        if name == "check":
            result = execute("check_prerequisites", "--require-spec", "--require-tasks",
                             "--include-tasks")
            if Path(result["FEATURE_DIR"]).resolve() != DOCS:
                raise ValueError("Выбран другой каталог спецификации.")
            print("Spec Kit нашёл spec.md, plan.md, tasks.md. Смысл документов не проверялся.")
            return
    if not (DOCS / target).is_file():
        raise ValueError(f"Не найден {target}. Проверьте .specify/feature.json.")
    print(f"Создан шаблон .work/m06/kit/{FEATURE}/{target}. Заполните его самостоятельно.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("init", "specify", "plan", "tasks", "check"))
    step = parser.parse_args().step
    try:
        if WORK.resolve() != WORK or KIT.resolve() != KIT:
            raise ValueError("Для пробы нужен отдельный обычный каталог .work/m06.")
        if not WORK.is_dir():
            raise ValueError("Сначала выполните python3 course.py start m06.")
        if step == "init":
            init()
        else:
            stage(step)
    except (OSError, ValueError, KeyError, AttributeError, subprocess.TimeoutExpired) as exc:
        parser.exit(2, f"Остановка на этапе {step}. {exc}\n")


if __name__ == "__main__":
    main()
