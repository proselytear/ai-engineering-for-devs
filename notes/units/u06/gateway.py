"""Последовательный опыт. Граница сервиса проходит внутри процесса Python."""
from dataclasses import dataclass
from time import perf_counter_ns

from harness import Hooks, read_spec, run
from inference import EXAMPLE, digest


@dataclass(frozen=True)
class Account:
    team: str
    role: str


@dataclass(frozen=True)
class Entry:
    owner: str
    answer: str


class Gateway:
    def __init__(self, rules, transport, work, quota, ready, reader=read_spec):
        self.rules = rules
        self.transport = transport
        self.work = work
        self.quota = quota
        self.ready = ready
        self.reader = reader
        self.used = {}
        self.entries = {}
        self.index = {}
        # Сеансы выданы стендом. Команда и роль не берутся из текста или аргументов LLM.
        self.first, self.second = object(), object()
        self.accounts = {self.first: Account("red", "forecast"),
                         self.second: Account("blue", "observe")}
        self.grants = {self.first, self.second}
        self.reads = []

    def read(self, session, revision):
        """Проверка у исполнителя до чтения файла или запуска дочернего процесса."""
        if session not in self.grants or revision != "B1":
            raise PermissionError("Нет права на редакцию")
        document = self.reader(revision)
        self.reads.append((self.accounts[session].team, revision))
        return document

    def open(self, session, record_id):
        """Прямое обращение к ранее найденной записи. Поиск можно обойти."""
        who = self.accounts.get(session)
        entry = self.entries.get(record_id)
        if who is None or entry is None:
            return None
        if self.rules.may_show(who.team, entry.owner, session in self.grants) is True:
            return entry.answer
        return None

    def request(self, session, allowed, *, cache=False):
        who = self.accounts[session]
        before = len(self.transport.attempts)
        reads_before = len(self.reads)
        started = perf_counter_ns()
        info = dict(team=who.team, role=who.role, allowed=allowed, ready=self.ready,
                    model=None, outcome="unknown", entry=None, quota=self.quota)
        key = None
        cached = None

        def policy(req):
            nonlocal key, cached
            if session not in self.grants or req["spec_rev"] != "B1":
                info["outcome"] = "access"
                return False
            if req["action"] == "read":
                return True
            if req["action"] != "send" or req["recipient"] != "local":
                return False
            model = self.rules.select(allowed, self.ready)
            info["model"] = model
            if model is None:
                info["outcome"] = "no_route"
                return False
            if model not in allowed or model not in self.ready:
                raise ValueError("Шлюз выбрал неподходящий маршрут")
            info["prompt_sha256"] = digest(req["text"])
            if cache:
                key = self.rules.partition(who.team, req["spec_rev"], model, info["prompt_sha256"])
                if key in self.index:
                    info["entry"] = self.index[key]
                    cached = self.open(session, info["entry"])
                    if cached is None:
                        info["outcome"] = "cache_denied"
                        return False
                    return True
            if self.rules.admit(who.team, dict(self.used), self.quota) is not True:
                info["outcome"] = "quota"
                return False
            return True

        def generate(req):
            if cached is not None:
                info["outcome"] = "hit"
                return cached
            self.used[who.team] = self.used.get(who.team, 0) + 1
            reply = self.transport.send(info["model"], req["text"], req["run_id"])
            # Кэшируем только отдельный учебный ответ, проверенный по B1.
            if cache and self.transport.reviewed:
                info["entry"] = req["run_id"]
                self.entries[req["run_id"]] = Entry(who.team, reply)
                self.index[key] = req["run_id"]
            info["outcome"] = "reply"
            return reply

        hooks = Hooks(policy=policy, read=lambda rev: self.read(session, rev),
                      retrieve=lambda req: EXAMPLE, model=generate)
        result = run("B", profile="measurement", hooks=hooks, task_id=f"B-{who.role}", work=self.work / who.team)
        if result["status"] == "error":
            if result["reason"] == "read_error":
                detail = "Проверьте инструмент чтения B1. Модель не вызывалась."
            elif self.transport.live and len(self.transport.attempts) > before:
                detail = "Начата попытка HTTP. Сверьте ответ сервера до повтора."
            else:
                detail = "Сверьте правила и пакет B1. Попыток HTTP в этом вызове нет."
            raise ValueError(f"{who.team}: Harness {result['reason']}. {detail}")
        for field in ("feature_trace_id", "task_id", "spec_rev", "run_id", "trace_id",
                      "version", "profile", "sends", "status"):
            info[field] = result[field]
        info.update(reads=len(self.reads) - reads_before,
                    attempts=len(self.transport.attempts) - before,
                    used=dict(self.used), elapsed_ms=round((perf_counter_ns() - started)/1e6, 2))
        return info, result["answer"]
