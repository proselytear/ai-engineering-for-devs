"""Готовит пять вариантов упражнения для автономного HTML без обращения к модели."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from evals.m02 import classify, decode, index_evidence


def cases():
    module = ROOT / "modules/m02"
    data = module / "data"
    schema = decode((module / "response.schema.json").read_bytes())
    lines = index_evidence(decode((data / "evidence.json").read_bytes()))
    examples = {key: (data / f"{key}.json").read_bytes() for key in ("A", "B", "C")}
    for line in ("L99", "L7"):
        version = {**decode(examples["C"]), "evidenceIds": [line]}
        examples[f"C со ссылкой {line}"] = json.dumps(version, ensure_ascii=False).encode()
    return [{"name": name, "answer": decode(raw), "result": classify(raw, schema, lines)}
            for name, raw in examples.items()]


if __name__ == "__main__":
    print(json.dumps(cases()))
