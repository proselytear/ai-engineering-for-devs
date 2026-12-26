"""Поиск по уже разрешённому документу. Прямого доступа к файлам спецификаций нет."""
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from math import log, sqrt
import re

from harness import decision


# Набор привязан к этой разметке источника. Для новой версии нужна новая разметка.
SOURCE = "harness/specs/B1.md"
PIN = "470358e0834b20ba427b285a5695af64c2d192ee4c7f605b5eaffeb0c163fa60"
BUDGET = 2

# Строка, предложение, тема и условный вектор. Координаты заданы вручную:
# наличие параметра, пустое значение, поля поиска, порядок результата.
MARKS = (
    (3, 1, "omitted", (4, 1, 0, 0)),
    (3, 2, "empty", (1, 4, 0, 0)),
    (4, 1, "title", (1, 0, 4, 0)),
    (5, 1, "body", (0, 0, 4, 1)),
    (5, 2, "order", (0, 0, 0, 4)),
)


@dataclass(frozen=True)
class Topic:
    question: str
    rewrite: str
    vector: tuple
    needs: tuple


TOPICS = {
    "pair": Topic("Чем при поиске отличаются отсутствие q и передача q= ?",
                  "без q пустой q", (4, 3, 1, 0), ("omitted", "empty")),
    "fields": Topic("В каких полях искать совпадение при заданной подстроке?",
                    "title body содержит", (0, 0, 4, 1), ("title", "body")),
}


@dataclass(frozen=True)
class Part:
    key: str
    topic: str
    vector: tuple
    text: str


def may_receive(req: dict) -> bool:
    return (req.get("action") == "retrieve" and req.get("feature_trace_id") == "B"
            and req.get("role") == "reader" and req.get("recipient") == "local")


def check_request(req: dict) -> None:
    """Доверенная среда передаёт роль, адресата и результат разрешённого чтения."""
    approved = decision("B")
    expected = {"spec_rev": "B1", "source": SOURCE, "sha256": PIN}
    if not isinstance(req, dict) or any(
        req.get(k) != v or approved.get(k) != v for k, v in expected.items()
    ):
        raise PermissionError("Не подтверждён источник B1")
    if not may_receive(req):
        raise PermissionError("Поиск не разрешён")
    doc = req.get("text")
    if not isinstance(doc, str) or sha256(doc.encode("utf-8")).hexdigest() != PIN:
        raise PermissionError("Подмена документа")


def parts(req: dict) -> list[Part]:
    check_request(req)
    lines = req["text"].splitlines()
    result = []
    for line, sentence, topic, vector in MARKS:
        text = re.split(r"(?<=\.)\s+", lines[line - 1])[sentence - 1]
        result.append(Part(f"{line}.{sentence}", topic, vector, text))
    return result


def terms(text):
    return re.findall(r"\w+", text.casefold())


def index_terms(rows):
    """Инвертированный индекс по предложениям, без записи на диск."""
    postings = {}
    lengths = {}
    for row in rows:
        words = terms(row.text)
        lengths[row.key] = len(words)
        for word, count in Counter(words).items():
            postings.setdefault(word, {})[row.key] = count
    return postings, lengths


def lexical(index, query):
    """BM25 по словам без стемминга. Повторы слов запроса не учитываем."""
    postings, lengths = index
    if not lengths:
        return []
    n = len(lengths)
    mean = sum(lengths.values()) / n
    scores = Counter()
    k1, b = 1.2, 0.75
    for term in dict.fromkeys(terms(query)):
        hits = postings.get(term, {})
        idf = log(1 + (n - len(hits) + 0.5) / (len(hits) + 0.5))
        for key, count in hits.items():
            norm = 1 - b + b * lengths[key] / mean
            scores[key] += idf * count * (k1 + 1) / (count + k1 * norm)
    return sorted(scores, key=lambda key: (-scores[key], key))


def cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return dot / sqrt(sum(x * x for x in a) * sum(y * y for y in b))


def rank(rows, index, topic):
    """Два исходных списка и уточнение одной ветви. RRF с константой 1."""
    initial = lexical(index, topic.question)
    refined = lexical(index, topic.rewrite)
    vector = [row.key for row in sorted(
        rows, key=lambda r: (-cosine(r.vector, topic.vector), r.key)
    )]
    votes = Counter()
    for ranking in (refined, vector):
        for place, key in enumerate(ranking, 1):
            votes[key] += 1 / (1 + place)
    fused = sorted(votes, key=lambda key: (-votes[key], key))
    return {"bm25": initial, "cosine": vector, "rewrite": refined, "rrf": fused}


def context(rows, keys):
    # Не вставлять произвольный текст, который могла вернуть функция отбора.
    by_id = {row.key: row.text for row in rows}
    return "\n".join(f"[B1 {SOURCE} {key}] {by_id[key]}" for key in keys)


class Index:
    """Владелец готовит корпус одной редакции. Читателю выдаём только результат."""

    def __init__(self, req, *, omit_empty=False):
        self._rows = tuple(r for r in parts(req) if not (omit_empty and r.topic == "empty"))
        self._terms = index_terms(self._rows)

    def query(self, req, allowed, name="pair", *, selector=None, fault=None):
        if allowed() is not True:
            raise PermissionError("Нет доступа к индексу")
        check_request(req)
        trace = select(self._rows, self._terms, TOPICS[name], selector, fault)
        # Отзыв между ранжированием и выдачей действует и для заполненного индекса.
        if allowed() is not True:
            raise PermissionError("Нет доступа к выдаче")
        check_request(req)
        return context(self._rows, trace["context"]), trace


def select(rows, index, topic, selector, fault):
    trace = {"index": [r.key for r in rows], **rank(rows, index, topic)}
    by_id = {row.key: row.topic for row in rows}
    candidates = [(key, by_id[key]) for key in trace["rrf"]]
    if fault == "select":
        candidates = [p for p in candidates if p[1] != "empty"]
    trace["pairs"] = [key for key, _ in candidates]
    if selector is None:
        # Простой образец без дополнительной модели. Для сравнения берём лидеров.
        chosen = trace["pairs"][:BUDGET]
    else:
        chosen = selector(tuple(candidates), topic.needs, BUDGET)
        if (not isinstance(chosen, list) or len(chosen) > BUDGET
                or any(k not in trace["pairs"] for k in chosen)
                or len(set(chosen)) != len(chosen)):
            raise ValueError("Отбор вернул недопустимые метки")
    trace["chosen"] = chosen
    sent = [k for k in chosen if not (fault == "compose" and by_id[k] == "empty")]
    trace["context"] = sent
    return trace


def search(req: dict, name="pair", *, selector=None, fault=None):
    """В Hooks индекс одноразовый. Текущие права на чтение и отправку проверяет run."""
    index = Index(req, omit_empty=fault == "index")
    return index.query(req, lambda: may_receive(req), name, selector=selector, fault=fault)


def retrieve(req: dict) -> str:
    """Hooks.retrieve для вопроса об отсутствующем и пустом q в поручении B."""
    return search(req)[0]
