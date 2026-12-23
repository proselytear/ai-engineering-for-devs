"""Local educational gateway. Only the proposal comes from the model."""
import hashlib
import json
from pathlib import Path
from uuid import uuid4

from . import policy, tools
from .journal import Journal
from .policy import canonical, confirmation, digest
from .replay import compare, recording

__all__ = ["Harness", "config", "confirmation", "recording"]

ROOT = Path(__file__).resolve().parent
CHECKS = ["schema", "workspace", "policy", "budget"]


def config(**overrides):
    options = json.loads((ROOT / "harness.json").read_text(encoding="utf-8"))
    options.update(overrides)
    if (set(options) != {"version", "limit", "tools", "max_bytes", "policy_timeout_s",
                         "policy", "write", "checks"}
            or type(options["version"]) is not int or options["version"] != 1
            or options["checks"] != CHECKS or type(options["write"]) is not bool
            or options["policy"] not in ("local", "opa", "opa-docker")
            or type(options["tools"]) is not list
            or any(type(t) is not str or t not in tools.SCHEMAS for t in options["tools"])
            or len(set(options["tools"])) != len(options["tools"])):
        raise ValueError("invalid version, checks, policy or tools")
    for field, low, high in (("limit", 0, 10000), ("policy_timeout_s", 1, 60),
                             ("max_bytes", 1, 65536)):
        if type(options[field]) is not int or not low <= options[field] <= high:
            raise ValueError(f"invalid {field}")
    return options


def versions():
    paths = ["__init__.py", "tools.py", "journal.py", "policy.py", "replay.py",
             "rules/gateway.rego"]
    return {path: hashlib.sha256((ROOT / path).read_bytes()).hexdigest() for path in paths}


class Harness:
    def __init__(self, directory, task="task-1", settings=None, service=None):
        if not tools.valid_name(task):
            raise ValueError("invalid task")
        options = config() if settings is None else config(**settings)
        self._settings = canonical(options)
        self.task = task
        self.service = service
        self.authorized = True
        self.policy_available = True
        self._versions = versions()
        # The operator owns the parent directory. Task names never become paths.
        path = Path(directory).resolve() / digest(task)
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        tools.identity(path)
        self.workspace = path / "work"
        self.workspace.mkdir(mode=0o700, exist_ok=True)
        self._workspace_id = tools.identity(self.workspace)
        contract = dict(task=task, settings=options, versions=self._versions,
                        workspace=self._workspace_id)
        self._journal = Journal(path, contract)
        self._config_id = digest(options)
        self._policy_id = digest([options["policy"], self._versions["policy.py"],
                                  self._versions["rules/gateway.rego"]])

    @property
    def settings(self):
        return json.loads(self._settings)

    def remaining(self):
        return self._journal.remaining()

    def trace(self):
        return self._journal.trace()

    def effects(self):
        return self._journal.effects()

    def lookup(self, operation):
        return {"decision": next((d for d in self.trace() if d["operation"] == operation), None),
                "executor": next((r for r in self.effects() if r["operation"] == operation), None)}

    def replay(self, current_input, record, **kwargs):
        copy = json.loads(canonical(record))
        metadata = compare(current_input, copy)
        if "difference" in metadata:
            return self._step(None, "replay", metadata, **kwargs)
        return self._step(copy["proposal"], "replay", metadata, **kwargs)

    def manual(self, current_input, proposal, **kwargs):
        if not isinstance(current_input, dict):
            raise ValueError("input must be a JSON object")
        return self._step(proposal, "manual", {"input_digest": digest(current_input)}, **kwargs)

    def call(self, proposal, **kwargs):
        return self._step(proposal, "direct", {}, **kwargs)

    def _step(self, proposal, source, metadata, *, actor="a", user="engineer",
              component="agent", project="demo", environment="TEST", approval=None,
              lose_reply=False):
        settings = self.settings
        operation = uuid4().hex
        entry = dict(task=self.task, operation=operation, source=source, **metadata,
                     config_digest=self._config_id, policy_digest=self._policy_id,
                     policy=settings["policy"], policy_decision="not_evaluated",
                     actor=actor if tools.valid_name(actor) else None,
                     status="denied", reason="invalid_request", result=None)
        if "difference" in metadata:
            entry.update(status="manual", reason="input_mismatch")
            self._journal.admit(entry)
            return entry
        try:
            # Snapshot before checking. Never dispatch a mutable proposal supplied by the caller.
            args = canonical(dict(proposal=proposal, user=user, component=component,
                                  project=project, environment=environment, approval=approval,
                                  write=settings["write"], authorized=self.authorized))
            if len(args) > 24 * settings["max_bytes"] + 4096:
                raise ValueError("input too large")
            context = json.loads(args)
            request = context["proposal"]
            reason = tools.validate(request, settings)
            if any(not tools.valid_name(v) for v in (actor, user, component, project, environment)):
                raise ValueError("invalid identity")
            if reason:
                entry.update(reason=reason, request_digest=digest(context))
            else:
                entry["request"] = context
        except (ValueError, TypeError, RecursionError):
            self._journal.admit(entry)
            return entry
        if reason:
            self._journal.admit(entry)
            return entry

        try:
            with tools.directory(self.workspace, self._workspace_id) as folder:
                tools.check_target(folder, request)
            if self._versions != versions():
                raise ValueError("runtime changed")
        except (OSError, ValueError):
            entry.update(reason="isolation_failed")
            self._journal.admit(entry)
            return entry

        reason = policy.decision(context, settings, self.policy_available)
        entry.update(policy_decision=reason, reason=reason)
        if reason == "allowed" and request["tool"].startswith("ci.") and self.service is None:
            entry["reason"] = "service_missing"
        self._journal.admit(entry)
        if entry["reason"] != "reserved":
            return entry

        def invoke():
            with tools.directory(self.workspace, self._workspace_id) as folder:
                return tools.execute(context, folder, settings["max_bytes"], self.service)

        outcome = self._journal.receive(entry, invoke)
        if lose_reply:
            entry.update(status="unknown", reason="reply_lost")
        else:
            status = outcome["status"]
            entry.update(status=status, reason={"ok": "completed", "error": "tool_error",
                                                 "unknown": "uncertain"}[status],
                         result=outcome["result"])
        self._journal.finish(entry)
        return entry
