"""Явное подключение Hooks(memory=memory) даёт исполнителю доступ к приёму из A."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

B1 = "470358e0834b20ba427b285a5695af64c2d192ee4c7f605b5eaffeb0c163fa60"
EVENTS = "5aca59bf4c733d98f8e7658e21aa522f36ddb301373be976a98ebe6312dd8394"
METHOD = "При проверке меняй одно условие, оставляя остальные неизменными."
HINT = f"[A-pair] {METHOD}"


def documents():
    text = Path(__file__).with_name("events.json").read_text(encoding="utf-8")
    if sha256(text.encode()).hexdigest() != EVENTS:
        raise ValueError("Изменены учебные события. Восстановите events.json.")
    return json.loads(text)


def replay(docs):
    """Маленькая модель статусов. Поиск по смыслу и генерация здесь отсутствуют."""
    rows = {k: dict(id="example-" + k, document_id=k, text=v) for k, v in docs.items()}
    active = {"A-pair", "old-case"}

    def shared():
        return [rows[k].copy() for k in sorted(active)]

    before = shared()
    active.remove("old-case")
    return dict(before=before, after=shared(), private=[rows["private-style"]],
                revoked=dict(id=rows["old-case"]["id"], state="invalidated"),
                reflect="В проверке A изолировали изменение заголовка. Так стоит строить пары проверок.",
                support=[rows["A-pair"]["id"]])


def experiment(*, live_bank=False):
    docs = documents()
    if live_bank:
        from .live import new_bank
        return new_bank(docs)
    return replay(docs)


def validated_hint(report):
    """Ни пересказ Reflect, ни текст произвольной найденной записи не уходят в Harness."""
    docs = documents()

    def index(part, expected):
        rows = report[part]
        by_doc = {row["document_id"]: row for row in rows}
        if len(rows) != len(expected) or set(by_doc) != expected:
            raise ValueError(f"{part}: потеря или примесь документов, ожидались {sorted(expected)}")
        for key, row in by_doc.items():
            if not row["id"] or row["text"] != docs[key]:
                raise ValueError(f"{part}: текст или идентификатор {key} не подтверждён")
        return by_doc

    before = index("before", {"A-pair", "old-case"})
    personal = index("private", {"private-style"})
    after = index("after", {"A-pair"})
    if len({r["id"] for r in [*before.values(), *personal.values()]}) != 3:
        raise ValueError("Идентификаторы фактов совпали")
    if report["revoked"] != {"id": before["old-case"]["id"], "state": "invalidated"}:
        raise ValueError("Отзыв прежнего совета не подтверждён")
    if before["A-pair"] != after["A-pair"] or not after["A-pair"]["text"].startswith(METHOD):
        raise ValueError("Потерян исходный приём")
    if not report["reflect"].strip():
        raise ValueError("Пустой ответ Reflect")
    return HINT


@dataclass
class Access:
    actor: str = "author"
    bank: str = "shared"
    active: bool = True


def permit(actor, bank, active):
    return actor == "author" and bank == "shared" and active is True


def hook(access, lookup, rule=permit):
    # Роль в поручении даёт вызывающая сторона. Поле role самого Harness означает чтение B1.
    def recall(req):
        if (not isinstance(req, dict) or req.get("action") != "memory" or req.get("feature_trace_id") != "B"
                or req.get("actor", access.actor) != access.actor or req.get("bank", access.bank) != access.bank
                or req.get("active", True) is not True
                or req.get("spec_rev") != "B1" or req.get("recipient") != "local"
                or req.get("role") != "reader" or req.get("source") != "harness/specs/B1.md"
                or req.get("sha256") != B1 or not isinstance(req.get("text"), str)
                or sha256(req["text"].encode()).hexdigest() != B1):
            return ""
        args = access.actor, access.bank, access.active
        if rule(*args) is not True or not permit(*args):
            return ""
        hint = lookup(access.bank)
        if args != (access.actor, access.bank, access.active) or access.active is not True:
            return ""
        if hint != HINT:
            raise ValueError("Попытка передать неразрешённое содержимое памяти")
        return hint

    return recall


def memory(req: dict) -> str:
    """Офлайн-профиль исполнителя. Для независимого ревью оставьте Hooks.memory пустым."""
    return hook(Access(), lambda _: validated_hint(experiment()))(req)
