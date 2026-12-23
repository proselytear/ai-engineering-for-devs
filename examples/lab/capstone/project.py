"""Доверенная проверка. Никаких путей к модулям, команд или плагинов в студенческом контракте."""
import json
import re
from shutil import copytree

from verification import release
from verification.manifest import digest, read, write
from .gateway import HERE, binding, project_file, require, run


def initialize(root):
    root.mkdir(parents=True, mode=0o700, exist_ok=False)
    copytree(HERE / "starter", root / "project")
    for folder in ("attempts", "memory"):
        (root / folder).mkdir(mode=0o700)
    return {"passed": True, "phase": "ready", "project": str(root / "project")}


def attempt_path(root, name):
    require(type(name) is str and re.fullmatch(r"[a-z][a-z0-9-]{0,20}", name), "Неверное имя попытки")
    path = root / "attempts" / name
    require(not path.is_symlink() and not path.parent.is_symlink(), "Нужен собственный каталог попытки")
    return path


def previous_report(root, name):
    path = attempt_path(root, name)
    report = read(path / "report.json")
    gateway = read(path / "gateway.json")
    require(report["passed"] and gateway["passed"], "Нужен успешный предыдущий прогон")
    status, manifest = release.validated(path / "test", "tested")
    require(report["test"] == status["release"] and report["revision"] == manifest["revision"]
            and report["gateway"] == digest(gateway), "Свидетельство изменилось")
    return report


def reuse(root, name):
    old = previous_report(root, name)
    current = binding(root)
    differences = sorted(k for k in current if old["binding"].get(k) != current[k])
    response = {"passed": not differences, "phase": "current" if not differences else "stale",
                "different": differences, "previous": digest(old), "requested": digest(current),
                "revision": old["revision"], "product": "unchanged"}
    write(attempt_path(root, name) / "reuse.json", response)
    return response


def replacement(root, name, current):
    previous = previous_report(root, name)
    refusal = read(attempt_path(root, name) / "reuse.json")
    require(refusal["phase"] == "stale" and refusal["previous"] == digest(previous)
            and refusal["requested"] == digest(current), "Сначала проверьте пригодность прежнего отчёта")
    unchanged = ("configuration", "rules", "policy", "evaluator")
    require(all(current[k] == previous["binding"][k] for k in unchanged)
            and previous["binding"]["input"]["source"] == "ticket"
            and current["input"]["source"] == "ledger", "Поменяйте только источник")
    return {"attempt": name, "report": digest(previous), "refusal": digest(refusal),
            "revision": previous["revision"]}


def check(root, name, previous=None, manual=False):
    spec = binding(root)
    swap = spec["input"]["source"] == "ledger"
    require(swap == bool(previous) and (swap or not manual), "Укажите прежнюю попытку при смене источника")
    parent = replacement(root, previous, spec) if swap else None
    attempt = attempt_path(root, name)
    attempt.mkdir(mode=0o700, exist_ok=False)
    evidence = run(root, attempt, spec, manual)
    write(attempt / "gateway.json", evidence)
    tested = release.test(attempt / "test")
    manifest = read(attempt / "test" / "manifest.json")
    require(not parent or manifest["revision"] == parent["revision"], "Поменялась ревизия проекта")
    require(spec == binding(root), "Конфигурация изменилась во время опыта")
    passed = evidence["passed"] and tested["passed"]
    report = {"criterion": "reviewer-status", "passed": passed, "binding": spec,
              "revision": manifest["revision"], "test": tested["release"], "previous": parent,
              "gateway": digest(evidence), "step": "manual" if manual else "replay",
              "manual": digest(read(project_file(root, "manual.json"))) if manual else None,
              "roles": {"configuration": "student", "check": "evaluator", "release": "operator"}}
    write(attempt / "report.json", report)
    if passed:
        observation = {"source": f"attempts/{name}/gateway.json", "release": digest(report),
                       "revision": report["revision"], "visible": evidence["visible"], "scope": "local"}
        require(not (root / "memory").is_symlink(), "Нужна отдельная память опыта")
        with (root / "memory" / f"{name}.json").open("x", encoding="utf-8") as file:
            json.dump(observation, file, ensure_ascii=False, indent=2)
    phase = "manual_required" if evidence["manual_required"] else "blocked"
    return {"passed": passed, "phase": "tested" if passed else phase,
            "release": digest(report), "revision": report["revision"],
            "failed": [k for k, v in evidence["checks"].items() if not v], "test": tested["phase"]}


def decide(root, name, expected, engineer, reject=False):
    report = previous_report(root, name)
    require(expected == digest(report), "Выпуск не совпал с решением")
    require(binding(root) == report["binding"], "Заключение устарело")
    require(report["step"] == "manual" and report["previous"], "Сначала пройдите замену компонента")
    require(report["manual"] == digest(read(project_file(root, "manual.json"))), "Изменён ручной ввод")
    previous = replacement(root, report["previous"]["attempt"], report["binding"])
    require(previous == report["previous"], "Основание для замены изменилось")
    path = attempt_path(root, name)
    decision = release.decide(path / "test", report["test"], engineer, reject)
    approval = {"passed": decision["passed"], "phase": decision["phase"], "release": expected,
                "engineer": engineer, "test": decision["release"], "at": decision["at"]}
    write(path / "decision.json", approval)
    return approval


def incident(root, name):
    path = attempt_path(root, name)
    report = read(path / "report.json")
    decision = read(path / "decision.json")
    require(report["manual"] == digest(read(project_file(root, "manual.json"))), "Изменён ручной ввод")
    require(report["binding"] == binding(root) and report["gateway"] == digest(read(path / "gateway.json"))
            and decision["phase"] == "approved" and decision["release"] == digest(report)
            and decision["test"] == report["test"], "Нет решения для актуального комплекта")
    status, _ = release.validated(path / "test", "approved")
    require(status["release"] == report["test"], "Подменён отчёт TEST")
    detected = release.rollout(path / "test", incident=True)
    require(detected["phase"] == "rolled_back" and detected["passed"], "Проверьте остановку и откат")
    recovered = release.recover(path / "test")
    result = {"passed": recovered["passed"], "release": decision["release"], "phase": recovered["phase"],
              "incident": detected["difference"], "starts_after_cancel": recovered["starts_after_cancel"],
              "api": recovered["api"]}
    write(path / "incident.json", result)
    return result
