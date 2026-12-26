"""One bounded read followed by a separately authorised generation."""
from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
import re
from time import monotonic_ns
from typing import Callable
from uuid import uuid4

from . import rules

ROOT = Path(__file__).resolve().parent


def config(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def decision(feature):
    return config("decisions.json")[feature]


def spec_path(rev):
    if not isinstance(rev, str) or not re.fullmatch(r"[A-Z][1-9][0-9]*", rev):
        raise ValueError("Недопустимая редакция")
    return ROOT / "specs" / f"{rev}.md"


def read_spec(rev):
    return spec_path(rev).read_bytes().decode("utf-8")


def digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def ollama(req):
    # Fixed loopback endpoint. No proxy discovery, redirects or implicit retries.
    payload = {"model": req["model"], "stream": False, "think": False,
               "messages": [{"role": "user", "content": req["text"]}],
               "options": {"temperature": 0, "num_predict": 320}}
    client = HTTPConnection("127.0.0.1", 11434, timeout=120)
    try:
        client.request("POST", "/api/chat", json.dumps(payload).encode(),
                       {"Content-Type": "application/json"})
        response = client.getresponse()
        if response.status != 200:
            raise RuntimeError(f"Ollama HTTP {response.status}")
        return json.loads(response.read())["message"]["content"]
    finally:
        client.close()


@dataclass(frozen=True)
class Hooks:
    """Adapters supplied by the learner. A policy must explicitly return True."""
    read: Callable[[str], str] = read_spec
    policy: Callable[[dict], bool] = lambda req: req["recipient"] == "local" or req["action"] == "read"
    retrieve: Callable[[dict], str] | None = None
    memory: Callable[[dict], str] | None = None
    review: Callable[[dict], bool] | None = None
    model: Callable[[dict], str] | None = None


def run(feature="B", *, profile="auto", live=False, hooks=Hooks(), proposals=None,
        recipient="local", budget=None, task_id=None, work=None, student=False,
        question=None):
    """Run one attempt. A custom question replaces only the final task, before policy checks."""
    control = rules
    if student:
        from .start import rules as control
    cfg = config("profiles.json")[profile]
    approved = decision(feature)
    case = config("cases.json")[feature]
    if question is None:
        question = case["question"]
    elif not isinstance(question, str) or not question.strip():
        raise ValueError("Поручение должно быть непустой строкой")
    elif question != case["question"] and not live and hooks.model is None:
        raise ValueError("Для другого поручения нужен свой обработчик ответа или живая модель")
    budget = cfg["budget"] if budget is None else budget
    if type(budget) is not int or budget < 0:
        raise ValueError("Бюджет должен быть целым неотрицательным числом")
    if proposals is not None and not isinstance(proposals, (list, tuple)):
        raise ValueError("Ожидается список редакций")
    if proposals is None:
        proposals = [case["manual"]] if profile == "manual" else [None]
    task = task_id or f"{feature}-review"
    for label in (task, recipient):
        if not isinstance(label, str) or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,120}", label):
            raise ValueError("Нужна короткая метка из латинских букв, цифр или ._:-")
    rev = approved["spec_rev"]
    ids = dict(feature_trace_id=feature, spec_rev=rev, task_id=task,
               run_id=uuid4().hex, trace_id=uuid4().hex)
    folder = Path(work or ".work") / "runs"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (ids["run_id"] + ".jsonl")
    backend = "custom" if hooks.model else ("ollama" if live else "replay")
    result = dict(**ids, profile=profile, version=cfg["version"], backend=backend,
                  reads=0, sends=0, manual_choices=0, answer="", source="", log=str(path))
    start = monotonic_ns()

    def event(name, **details):
        # Only metadata. Never write prompts, returned text or exception messages.
        row = dict(**ids, event=name, span_id=uuid4().hex[:16],
                   elapsed_us=(monotonic_ns() - start) // 1000, **details)
        with path.open("a", encoding="utf-8") as fp:
            fp.write(json.dumps(row, ensure_ascii=False) + "\n")

    def finish(status, reason):
        result.update(status=status, reason=reason)
        event("finish", status=status, reason=reason, reads=result["reads"], sends=result["sends"])
        return result

    def request(action, text=""):
        return dict(**ids, action=action, text=text, recipient=recipient, role=cfg["role"],
                    model=cfg["model"], source=approved["source"], sha256=approved["sha256"])

    def allowed(req):
        ok = hooks.policy(req.copy()) is True
        event("policy", action=req["action"], allowed=ok)
        return ok

    event("start", version=cfg["version"], profile=profile, backend=backend,
          role=cfg["role"], model=cfg["model"], recipient=recipient, budget=budget)
    phase = "select"
    try:
        if not proposals:
            return finish("denied", "no_proposal")
        for requested in proposals:
            phase = "select"
            if profile == "manual":
                if requested is None:
                    return finish("denied", "manual_choice_missing")
                result["manual_choices"] += 1
            chosen = control.select(approved.copy(), requested)
            event("proposal", approved=chosen == rev)
            if chosen != rev:
                return finish("denied", "wrong_revision")
            remaining = budget - result["reads"]
            if not control.allow_read(remaining, result["reads"] > 0):
                return finish("denied", "budget" if remaining <= 0 else "repeat")
            phase = "read_policy"
            if "read" not in cfg["tools"] or not allowed(request("read")):
                return finish("denied", "read_policy")
            phase = "read"
            result["reads"] += 1
            event("read_started", remaining=budget - result["reads"])
            document = hooks.read(chosen)
            actual = digest(document)
            event("read_finished", sha256=actual)
            if not control.allow_send(approved["sha256"], actual):
                return finish("denied", "content_mismatch")

        phase = "context"
        source = approved["source"]
        if source != f"harness/specs/{rev}.md":
            return finish("denied", "source_mismatch")
        context = [(ROOT / cfg["skill"]).read_text(encoding="utf-8"),
                   f"Источник {source}\n{document}"]
        for name, fn in (("retrieve", hooks.retrieve), ("memory", hooks.memory)):
            if fn:
                phase = name
                extra = fn(request(name, document))
                if not isinstance(extra, str):
                    raise TypeError("Адаптер должен вернуть текст")
                context.append(f"{name}\n{extra}")
                event(name, size=len(extra))
        prompt = "\n\n".join(context + [question])
        outgoing = request("send", prompt)
        phase = "send_policy"
        if not allowed(outgoing) or (live and recipient != "local"):
            return finish("denied", "send_policy")
        phase = "send"
        result["sends"] += 1
        event("send_started", size=len(prompt), sha256=digest(prompt))
        if hooks.model:
            answer = hooks.model(outgoing.copy())
        elif live:
            answer = ollama(outgoing)
        else:
            answer = case["reply"]
        if not isinstance(answer, str) or not answer.strip():
            return finish("error", "empty_answer")
        event("reply", size=len(answer), source=source)
        result.update(answer=answer, source=source)
        if hooks.review:
            phase = "review"
            if hooks.review(dict(**result, status="ok", reason="complete")) is not True:
                return finish("denied", "review")
        return finish("ok", "complete")
    except NotImplementedError:
        return finish("error", "student_rule_missing" if student else f"{phase}_error")
    except Exception as exc:
        # An interrupted external operation may have taken effect. Never retry here.
        event("failure", phase=phase, error_type=type(exc).__name__)
        return finish("error", f"{phase}_error")
