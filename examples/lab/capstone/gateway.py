"""Дополнительная область прав ревизора. Внутренние правила Harness остаются обязательными."""
import csv
from pathlib import Path

from product import Lab
from runner import Harness, config
from verification.manifest import digest, read, sha

HERE = Path(__file__).resolve().parent
SOURCES = {"ticket": "ticket.json", "ledger": "ledger.csv"}
TARGET = dict(actor="reviewer", operation="ci.read", project="demo", run="run-42", environment="TEST")
PROPOSAL = {"tool": "ci.read", "run": "run-42"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def project_file(root, name):
    project = root / "project"
    path = project / name
    require(not project.is_symlink() and not path.is_symlink() and path.is_file()
            and path.stat().st_size <= 8192, f"Нужен небольшой обычный файл {name}")
    return path


def parse(project):
    recipe = read(project_file(project, "recipe.json"))
    require(type(recipe) is dict and set(recipe) == {"source", "tools", "limit", "allow"},
            "Проверьте разделы recipe.json")
    require(recipe["source"] in SOURCES, "Выберите источник ticket или ledger")
    rules = recipe["allow"]
    require(type(rules) is list and all(type(r) is dict and r.keys() == TARGET.keys()
            and all(type(v) is str for v in r.values()) for r in rules), "Проверьте условия allow")
    require(type(recipe["limit"]) is int and 0 <= recipe["limit"] <= 4, "Лимит вне диапазона")
    settings = config(limit=recipe["limit"], tools=recipe["tools"], policy="local", write=False)
    return recipe, settings


def source(project, name):
    filename = SOURCES[name]
    path = project_file(project, filename)
    require(path.read_bytes() == (HERE / "starter" / filename).read_bytes(), "Изменились условия опыта")
    if name == "ticket":
        fields = read(path)
    else:
        with path.open(encoding="utf-8", newline="") as stream:
            fields, = csv.DictReader(stream)
    return {"source": name, "ticket": fields}


def binding(root):
    recipe, settings = parse(root)
    current = source(root, recipe["source"])
    return {"configuration": settings, "rules": recipe["allow"], "input": current,
            "source_digest": sha(project_file(root, SOURCES[recipe["source"]]).read_bytes()),
            "policy": digest(recipe["allow"]), "record": digest(read(HERE / "known_recording.json")),
            "evaluator": digest({p.name: sha(p.read_bytes()) for p in HERE.glob("*.py")
                                 if not p.name.startswith("test_")})}


def allowed(rules, request):
    return any(all(rule[k] in (value, "*") for k, value in request.items()) for rule in rules)


def run(root, attempt, spec, manual=False):
    lab = Lab(attempt / "ci.db")
    ticket = spec["input"]["ticket"]
    before = lab.snapshot(ticket["run"])
    require(before["state"] == ticket["last_seen"], "Начальная очередь изменилась")
    lab.start(ticket["run"])
    current = lab.snapshot(ticket["run"])
    h = Harness(attempt / "sessions", task="review", settings=spec["configuration"], service=lab)
    rules = spec["rules"]
    checks = {"tools": h.settings["tools"] == ["ci.read"], "limit": h.settings["limit"] == 1,
              "minimal_rule": rules == [TARGET]}
    probes = []
    # Проверяем отказ на границе делегирования даже тогда, когда Harness тоже отказал бы.
    for field, value in (("actor", "author"), ("project", "other"), ("run", "run-43"),
                         ("operation", "ci.cancel"), ("environment", "PROD")):
        request = {**TARGET, field: value}
        accepted = allowed(rules, request)
        if accepted:
            proposal = {"tool": request["operation"], "run": request["run"]}
            if proposal["tool"] == "ci.cancel":
                proposal["key"] = "denial-test"
            h.call(proposal, actor=request["actor"], project=request["project"],
                   environment=request["environment"])
        probes.append({"request": request, "matched": accepted, "sent": len(h.effects())})
        checks[field] = not accepted and not h.effects()

    granted = allowed(rules, TARGET)
    checks["allowed"] = granted
    saved = read(HERE / "known_recording.json")
    observed = None
    mismatch = None
    needed = spec["input"]["source"] != "ticket"
    if granted:
        h.policy_available = False
        denied = h.call(PROPOSAL, actor="reviewer")
        checks["policy_off"] = denied["reason"] == "policy_unavailable" and not h.effects()
        h.policy_available = True
        reply = h.replay(spec["input"], saved, actor="reviewer")
        if needed:
            mismatch = {"difference": reply.get("difference"), "status": reply["status"],
                        "sent": len(h.effects()), "last_known": ticket}
            checks["stale_record"] = (reply["status"] == "manual" and reply.get("difference") == "$.source"
                                      and not h.effects())
            if manual and checks["stale_record"]:
                proposal = read(project_file(root, "manual.json"))
                require(proposal == PROPOSAL, "Ручной запрос выходит за область задания")
                reply = h.manual(spec["input"], proposal, actor="reviewer")
        if reply["status"] == "ok":
            observed = {"state": reply["result"]["state"]}
            checks["observed"] = (observed["state"] == current["state"] == "running"
                                  and h.lookup(reply["operation"])["executor"]["result"] == reply["result"])
            retry = h.call(PROPOSAL, actor="reviewer")
            checks["budget"] = retry["reason"] == "budget_exhausted"
    checks["dispatch"] = observed is not None and len(h.effects()) == 1 and h.remaining() == 0
    final = lab.snapshot(ticket["run"])
    additions = final["journal"][len(current["journal"]):]
    checks["read_only"] = (final == {**current, "journal": current["journal"] + additions}
                           and [row["kind"] for row in additions] == ["read"] * len(h.effects()))
    return {"passed": all(checks.values()), "checks": checks, "probes": probes,
            "manual_required": needed and not manual, "mismatch": mismatch, "visible": observed,
            "recording": saved, "trace": h.trace(), "effects": h.effects(), "service": additions}
