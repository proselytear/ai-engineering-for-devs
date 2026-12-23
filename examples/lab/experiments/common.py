import csv
from pathlib import Path

from verification.manifest import read, write, digest, sha

DATA = Path(__file__).with_name("data")


def rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def table(path, data):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(data[0]))
        writer.writeheader()
        writer.writerows(data)


def require(condition, message):
    if not condition:
        raise ValueError(message)
