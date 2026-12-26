"""Локальный координатор. Хранилище отчётов отделено от карточки приёмки."""
import json
import sqlite3
from contextlib import contextmanager, closing
from hashlib import sha256
from uuid import uuid4

ROLES = ("forecast", "observe")


def pack(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def stamp(item):
    return sha256(pack(item).encode()).hexdigest()


def validate(item):
    """Формат учебного снимка. Поведение поиска проверим позже, при объединении."""
    require(isinstance(item, dict) and set(item) == {"notes", "q", "events", *ROLES},
            "Нужны notes, q, events, forecast и observe")
    notes = item["notes"]
    require(isinstance(notes, list) and 1 <= len(notes) <= 20, "Ожидается 1–20 заметок")
    for row in notes:
        require(isinstance(row, dict) and set(row) == {"id", "title", "body"}
                and type(row["id"]) is int and row["id"] > 0
                and all(isinstance(row[k], str) for k in ("title", "body")),
                "Проверьте id, title и body")
    ids = [row["id"] for row in notes]
    require(ids == sorted(set(ids)), "Нужны разные id по возрастанию")
    require(isinstance(item["q"], str) and item["q"], "Для этой пробы нужен непустой q")
    require(isinstance(item["events"], list) and item["events"]
            and all(isinstance(e, dict) for e in item["events"]), "Нужна запись событий")
    return item


def report_ok(report):
    return (isinstance(report, dict) and set(report) == {"ids", "reason"}
            and isinstance(report["ids"], list)
            and all(type(i) is int for i in report["ids"])
            and isinstance(report["reason"], str) and bool(report["reason"].strip()))


def evaluate(item, reports):
    """Независимая сверка с B1, затем проверка отдельного решения пользователя."""
    def expected(q):
        return {"q": q, "status": 200,
                "ids": [n["id"] for n in item["notes"] if q in n["title"]]}

    first, *extra = item["events"]
    target = expected(item["q"])
    if pack(first) != pack(target):
        return "GET расходится с B1"
    if extra:
        hint = extra[0].get("suggestion")
        if target["ids"] or set(extra[0]) != {"suggestion"}:
            return "неожиданная подсказка"
        if hint is not None and (not isinstance(hint, str) or not hint):
            return "неверный формат подсказки"
        if hint is not None and not expected(hint)["ids"]:
            return "подсказка не соответствует заголовкам"
        if len(extra) > 1:
            if not hint or len(extra) != 3 or extra[1] != {"confirm": hint}:
                return "повтор без подтверждения"
            if pack(extra[2]) != pack(expected(hint)):
                return "после подтверждения неверный GET"
    for role in ROLES:
        if not report_ok(reports[role]):
            return "формат отчёта " + role
        if reports[role]["ids"] != target["ids"]:
            return "неверные id в " + role
    return "принято"


def assignment(role, snapshot, now, number):
    return dict(task="B-" + role, assignment=f"{role}-{number}", operation=uuid4().hex,
                spec_rev="B1", snapshot=snapshot, until=now + 10, waiting=True)


def admit(current, event):
    """Базовое правило образца. В режиме --student его заменяет student.admit."""
    return current["waiting"] and current["now"] < current["until"] and all(
        current[key] == event[key] for key in ("task", "assignment", "operation", "spec_rev", "snapshot"))


@contextmanager
def tx(folder):
    # Защита переходов даже при двух одновременных resume. LLM здесь не вызываем.
    db = folder / "state.db"
    require(db.is_file() and not db.is_symlink(), "Нет контрольной точки этого опыта")
    with closing(sqlite3.connect(db, timeout=3)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        yield con


def log(con, message):
    con.execute("INSERT INTO history VALUES (?)", (message,))


def load(con):
    version, data = con.execute("SELECT version, data FROM card").fetchone()
    return version, json.loads(data)


def store(con, version, card):
    return con.execute("UPDATE card SET data=?, version=version+1 WHERE version=?",
                       (pack(card), version)).rowcount == 1


def initialize(folder, item, spec, live, student):
    folder.mkdir(mode=0o700, exist_ok=False)
    (folder / "state.db").touch(exist_ok=False)
    snapshot = stamp(item)
    slots = {r: assignment(r, snapshot, 0, 1) for r in ROLES}
    card = dict(slots=slots, now=0, item=item, spec=spec, live=live, student=student,
                reports={}, verdict=None, snapshot=snapshot, original=slots["observe"]["operation"])
    with tx(folder) as con:
        con.execute("CREATE TABLE card(version INTEGER, data TEXT)")
        con.execute("CREATE TABLE history(message TEXT)")
        con.execute("CREATE TABLE jobs(op TEXT PRIMARY KEY, proposal TEXT, result TEXT)")
        con.execute("INSERT INTO card VALUES(0,?)", (pack(card),))
        log(con, "назначены forecast-1 и observe-1 для B1")
    return card


def reserve(folder, slot, version):
    # Ключ связан ровно с одним намерением. Неизвестный исход требует разбора.
    event = {k: slot[k] for k in ("task", "assignment", "operation", "spec_rev", "snapshot")}
    event["version"] = version
    with tx(folder) as con:
        cur = con.execute("INSERT OR IGNORE INTO jobs(op,proposal) VALUES(?,?)",
                          (slot["operation"], pack(event)))
        require(cur.rowcount == 1, "Попытка уже начата. Сначала проверьте её исход")
        log(con, "начато " + slot["assignment"])


def save_report(folder, slot, result):
    with tx(folder) as con:
        n = con.execute("UPDATE jobs SET result=? WHERE op=? AND result IS NULL",
                        (pack(result), slot["operation"])).rowcount
        require(n == 1, "Нет ожидаемой операции")
        log(con, "сохранён отчёт " + slot["assignment"] + " • " + result["status"])


def replace(folder):
    """Передвинуть учебные часы к границе срока и заменить одно назначение."""
    with tx(folder) as con:
        version, card = load(con)
        old = card["slots"]["observe"]
        require(old["waiting"] and old["operation"] == card["original"],
                "Заменять можно лишь ожидаемое первое назначение observe")
        known = con.execute("SELECT result FROM jobs WHERE op=?", (old["operation"],)).fetchone()
        require(known and known[0] and json.loads(known[0])["status"] == "ok",
                "Сначала выясните исход попытки. Замена заблокирована")
        card["now"] = old["until"]
        card["slots"]["observe"] = assignment("observe", card["snapshot"], card["now"], 2)
        require(store(con, version, card), "Карточка изменилась")
        log(con, "срок observe-1 истёк, назначен observe-2")


def deliver(folder, role, op, rule):
    with tx(folder) as con:
        job = con.execute("SELECT proposal,result FROM jobs WHERE op=?", (op,)).fetchone()
        require(job and job[1], "Исход неизвестен. Сверьте журнал запуска, повтор заблокирован")
        event, result = map(json.loads, job)
        version, card = load(con)
        current = dict(card["slots"][role], now=card["now"])
        if rule(current.copy(), event.copy()) is not True:
            log(con, "пропуск " + event["assignment"] + " • " +
                ("повтор" if current["operation"] == op else "старое назначение"))
            return
        require(result["status"] == "ok" and result["task_id"] == current["task"]
                and result["assignment"] == current["assignment"] and result["operation"] == op
                and result["spec_rev"] == current["spec_rev"] and result["feature_trace_id"] == "B",
                "Нет подтверждённого отчёта. Проверьте запуск Harness и доступ к модели")
        require(stamp(card["item"]) == current["snapshot"], "Изменился снимок")
        # Обе ветви читали прежнюю версию. Устаревший UPDATE не должен затереть первую.
        card["reports"][role] = result["answer"]
        card["slots"][role]["waiting"] = False
        if not store(con, event["version"], card):
            log(con, f"конфликт версий {event['version']} и {version}")
            version, fresh = load(con)
            require(rule(dict(fresh["slots"][role], now=fresh["now"]), event.copy()) is True,
                    "После перечитывания назначение недействительно")
            fresh["reports"][role] = result["answer"]
            fresh["slots"][role]["waiting"] = False
            require(store(con, version, fresh), "Повторный конфликт")
            card = fresh
        log(con, "учтено " + event["assignment"])
        if set(card["reports"]) == set(ROLES):
            require(card["verdict"] is None, "Попытка второго объединения")
            card["verdict"] = evaluate(card["item"], card["reports"])
            require(store(con, version + 1, card), "Решение устарело")
            log(con, "объединение • " + card["verdict"])


def state(folder):
    with tx(folder) as con:
        version, card = load(con)
        history = [s for s, in con.execute("SELECT message FROM history ORDER BY rowid")]
        jobs = [json.loads(result) if result else dict(json.loads(proposal), status="unknown")
                for proposal, result in con.execute("SELECT proposal,result FROM jobs ORDER BY rowid")]
    return version, card, history, jobs
