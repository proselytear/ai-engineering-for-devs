"""Small deterministic retrieval experiment with prepared vectors and local sources."""
from hashlib import sha256
import json
from math import hypot
from pathlib import Path
import re

DATA = Path(__file__).resolve().with_name("data")


def load(name, data=DATA):
    return json.loads((data / name).read_text(encoding="utf-8"))


def cosine(left, right):
    if len(left) != len(right) or not hypot(*left) or not hypot(*right):
        raise ValueError("Нужны два ненулевых вектора одной размерности")
    return sum(a * b for a, b in zip(left, right)) / (hypot(*left) * hypot(*right))


def tokenize(text):
    """Toy reversible tokenizer, not the tokenizer of any commercial model."""
    return re.findall(r"\s+|\w+|[^\s\w]", text)


def index(*, role="engineer", policy=True, exclude=(), data=DATA):
    task = load("sessions.json", data)
    catalog = load("catalog.json", data)
    if set(exclude) - {item["id"] for item in catalog}:
        raise ValueError("Нет такого идентификатора в учебном каталоге")
    selected = []
    skipped = {"scope": 0, "offline": 0, "stale": 0}
    for item in catalog:
        if (policy is not True or role not in item["roles"]
                or item["project"] != task["project"] or item["revision"] != task["revision"]):
            skipped["scope"] += 1
            continue
        if item["id"] in exclude:
            skipped["offline"] += 1
            continue
        path = data / "sources" / item["file"]
        if not path.is_file():
            skipped["offline"] += 1
            continue
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != item["sha256"]:
            skipped["stale"] += 1
            continue
        lines = raw.decode("utf-8").splitlines()
        start, end = item["lines"]
        if not 1 <= start <= end <= len(lines):
            raise ValueError("Неверный диапазон строк")
        selected.append({**item, "text": "\n".join(lines[start-1:end])})
    return selected, skipped


def search(*, mode="hybrid", identifier=None, limit=3, data=DATA, **options):
    task = load("sessions.json", data)
    if mode not in ("identifier", "vector", "hybrid", "none") or limit < 1:
        raise ValueError("Неверный режим или размер выдачи")
    if mode == "none":
        return {"mode": mode, "hits": [], "skipped": {}}
    term = task["identifier"] if identifier is None else identifier
    if not term.isidentifier():
        raise ValueError("Ожидался идентификатор")
    fragments, skipped = index(data=data, **options)
    hits = []
    for doc in fragments:
        exact = term in re.findall(r"\w+", doc["text"])
        similarity = cosine(task["query_vector"], doc["vector"])
        if mode == "identifier" and not exact:
            continue
        score = {"identifier": 1, "vector": similarity, "hybrid": similarity + int(exact)}[mode]
        hits.append({k: doc[k] for k in ("id", "revision", "file", "lines", "sha256", "text")}
                    | {"match": exact, "cosine": round(similarity, 6), "score": round(score, 6)})
    ordered = sorted(hits, key=lambda hit: (-hit["score"], hit["id"]))
    return {"mode": mode, "hits": ordered[:limit], "skipped": skipped}


def context(*, window=320, reserve=80, data=DATA, **options):
    task = load("sessions.json", data)
    result = search(data=data, **options)
    prompt = "\n".join([task["system"], task["task"], task["history"]])
    if not (0 <= reserve < window) or len(tokenize(prompt)) > window - reserve:
        raise ValueError("Окно не вмещает исходную задачу и резерв")
    sources, dropped = [], []
    for hit in result["hits"]:
        start, end = hit["lines"]
        citation = f'[{hit["revision"]}/{hit["file"]} L{start}-L{end}]'
        candidate = f'{prompt}\n{citation}\n{hit["text"]}'
        if len(tokenize(candidate)) > window - reserve:
            dropped.append(hit["id"])
            continue
        prompt = candidate
        sources.append(hit["id"])
    return dict(result, sources=sources, dropped=dropped, prompt=prompt,
                input_sha256=sha256(prompt.encode()).hexdigest(),
                input_tokens=len(tokenize(prompt)), window=window, reserve=reserve)


def sessions(*, data=DATA):
    fixture = load("sessions.json", data)
    vocabulary, traces = {}, []

    def ids(text):
        return [vocabulary.setdefault(piece, len(vocabulary)) for piece in tokenize(text)]

    for pair in fixture["sessions"]:
        evidence = context(mode="hybrid" if pair["search"] else "none", data=data)
        if evidence["input_sha256"] != pair["input_sha256"]:
            raise ValueError(f'Вход {pair["id"]} изменился. Возврат старого ответа запрещён')
        output_ids = ids(pair["output"])
        if len(output_ids) > evidence["reserve"]:
            raise ValueError("Ответ не укладывается в резерв")
        traces.append(dict(pair, input_ids=ids(evidence["prompt"]), output_ids=output_ids,
                           tokens_per_second=round(1000 * len(output_ids) / pair["decode_ms"], 2),
                           total_ms=sum(pair[k] for k in ("retrieval_ms", "prefill_ms", "decode_ms")),
                           context=evidence))
    return dict(origin=fixture["origin"], vocabulary=list(vocabulary), traces=traces)


def metrics(hits, relevant):
    observed = {hit["id"] for hit in hits}
    found = len(observed & relevant)
    return dict(precision=found / len(observed) if observed else None,
                recall=found / len(relevant) if relevant else None)
