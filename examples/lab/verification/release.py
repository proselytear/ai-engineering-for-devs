"""Приёмка TEST и переходы выпуска. Рабочий каталог принадлежит одному оператору."""
from datetime import datetime, timezone
from uuid import uuid4

from . import deployment
from .manifest import LAB, build_manifest, digest, probe, read, sources, stage, write
from .reviewer import comparison

REPORTS = ("product", "harness", "controls", "reviewer")


def now():
    return datetime.now(timezone.utc).isoformat()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def save(directory, phase, release, passed, **details):
    status = {"phase": phase, "release": release, "passed": passed, "at": now(), **details}
    write(directory / "status.json", status)
    return status


def verify_files(directory, manifest, check_sources=True):
    require(sources(directory / "bundle") == manifest["files"], "Комплект TEST изменён")
    if check_sources:
        current = build_manifest(sources(LAB), manifest["variant"])
        for field in ("revision", "harness", "evaluator", "runtime", "files"):
            require(current[field] == manifest[field], f"Изменилось поле {field}. Повторите TEST")


def test(directory, variant="good"):
    require(variant in ("good", "old", "duplicate"), "Неизвестный вариант сборки")
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    started = now()
    manifest = stage(directory, variant)
    verify_files(directory, manifest)
    bundle = directory / "bundle"
    service = probe(bundle, directory / "product", "suite", variant=variant)
    harness = probe(bundle, directory / "harness", "harness")
    old = probe(bundle, directory / "old", "suite", variant="old")
    duplicate = probe(bundle, directory / "duplicate", "suite", variant="duplicate")
    controls = {
        "passed": (old["failed"] == ["C1"] and "no_start" in old["cases"]["C1"]["failed"]
                   and duplicate["failed"] == ["C3"] and "one_outbox" in duplicate["cases"]["C3"]["failed"]),
        "old": old, "duplicate": duplicate,
    }
    reports = {"product": service, "harness": harness, "controls": controls, "reviewer": comparison()}
    for name, report in reports.items():
        write(directory / f"{name}.json", report)
    verify_files(directory, manifest)
    manifest.update(run_id=uuid4().hex, started=started, finished=now(),
                    reports={name: digest(value) for name, value in reports.items()})
    release = digest(manifest)
    write(directory / "manifest.json", manifest)
    accepted = service["passed"] and harness["passed"] and controls["passed"]
    return save(directory, "tested" if accepted else "blocked", release, accepted,
                product=service["failed"], harness=harness["failed"], controls=controls["passed"],
                reviewer=reports["reviewer"]["decision"])


def validated(directory, phase, *, check_sources=True):
    status = read(directory / "status.json")
    require(status["phase"] == phase, f"Нужен этап {phase}, получен {status['phase']}")
    manifest = read(directory / "manifest.json")
    release = digest(manifest)
    require(status["release"] == release, "Состав выпуска изменён")
    verify_files(directory, manifest, check_sources)
    for name in REPORTS:
        report = read(directory / f"{name}.json")
        require(manifest["reports"][name] == digest(report), f"Изменён отчёт {name}")
        if name != "reviewer":
            require(report["passed"] is True, f"Приёмка {name} не пройдена")
    if phase != "tested":
        decision = read(directory / "decision.json")
        require(decision["release"] == release and decision["engineer"] == "operator"
                and decision["approved"] is True, "Нет подтверждения инженера для этого выпуска")
        require(status["decision"] == digest(decision), "Подменено решение инженера")
    return status, manifest


def decide(directory, release, engineer, reject=False):
    require(engineer == "operator", "Подтвердить учебный выпуск может только operator")
    status, _ = validated(directory, "tested")
    require(status["release"] == release, "Решение относится к другому выпуску")
    decision = {"engineer": engineer, "release": release, "approved": not reject, "at": now()}
    write(directory / "decision.json", decision)
    return save(directory, "rejected" if reject else "approved", release, True, decision=digest(decision))


def rollout(directory, incident=False):
    status, manifest = validated(directory, "approved")
    report = deployment.rollout(directory, manifest, incident)
    write(directory / "rollout.json", report)
    phase = "deployed" if not report["stopped"] else "rolled_back"
    if not report["passed"] and not report.get("rollback", {}).get("passed"):
        phase = "blocked"
    return save(directory, phase, status["release"], report["passed"], decision=status["decision"],
                rollout=digest(report), stopped=report["stopped"], difference=report["waves"][-1]["difference"])


def previous_rollout(directory, status):
    report = read(directory / "rollout.json")
    require(digest(report) == status["rollout"], "Запись поставки изменилась")
    return report


def rollback(directory):
    status, manifest = validated(directory, "deployed", check_sources=False)
    report = previous_rollout(directory, status)
    audit = deployment.rollback(directory, manifest, report["waves"])
    write(directory / "rollback.json", audit)
    return save(directory, "rolled_back" if audit["passed"] else "blocked", status["release"],
                audit["passed"], decision=status["decision"], rollout=status["rollout"], audit=digest(audit))


def recover(directory):
    status, manifest = validated(directory, "rolled_back")
    report = previous_rollout(directory, status)
    require(report["incident"] and report["passed"] and report["rollback"]["passed"],
            "Для регрессии нужен подтверждённый учебный инцидент и успешный откат")
    results = deployment.recover(directory, manifest, status["release"], report)
    write(directory / "regression.json", results)
    return save(directory, "recovered" if results["passed"] else "blocked", status["release"],
                results["passed"], decision=status["decision"], regression=digest(results), api="v1",
                starts_after_cancel=results.get("starts_after_cancel"))
