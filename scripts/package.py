"""Собирает автономные архивы М01 по явному списку файлов. Git не нужен."""

import argparse
import hashlib
import io
import json
import posixpath
import re
import sys
import tempfile
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from evals.m01 import differences
from harness.attempt import VERSION


MODULE = "modules/m01"
LECTURES = [f"l{i:02}" for i in range(1, 6)]
SCENARIOS = ["lost-response", "two-purchases"]
DATA = ["before.json", "client.jsonl", "server.jsonl", "orders.json", "agent-A.txt"]
JAVA_CLASSES = [
    "CreateOrder", "Order", "OrderController", "OrderService", "InMemoryOrderStore",
    "OrdersApplication", "PortFileWriter",
]
CODE = [
    "course.py", "start.md", "harness/live.py", "harness/attempt.py", "harness/README.md",
    "evals/m01.py", "orders/pom.xml", "orders/README.md", "orders/openapi.yaml",
    "orders/mvnw", "orders/mvnw.cmd", "orders/.mvn/wrapper/maven-wrapper.properties",
    "orders/src/main/resources/application.properties",
    *(f"orders/src/main/java/course/orders/{name}.java" for name in JAVA_CLASSES),
    *(f"orders/src/test/java/course/orders/{name}Test.java"
      for name in ("OrderApi", "OrderService", "PortFileWriter")),
]
LESSONS = [
    f"{MODULE}/README.md", f"{MODULE}/lab.md", f"{MODULE}/check.md",
    *(f"{MODULE}/lectures/{n}.md" for n in LECTURES),
    *(f"{MODULE}/media/{n}.{ext}" for n in LECTURES for ext in ("md", "vtt")),
    *(f"{MODULE}/data/{case}/{file}" for case in SCENARIOS for file in DATA),
]
REVIEW = [f"{MODULE}/review.md", f"{MODULE}/example.json"]


def read_text(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Отсутствует обычный файл {path.name}")
    contents = path.read_bytes()
    text = contents.decode("utf-8")
    if not text.strip() or "\0" in text:
        raise ValueError(f"Пустой или двоичный файл {path.name}")
    if re.search(r"file:/|/(Users|home|private|tmp)/|[A-Za-z]:[\\/]Users[\\/]", text):
        raise ValueError(f"Локальный путь в {path.name}")
    if path.suffix == ".vtt" and not (text.startswith("WEBVTT") and "-->" in text):
        raise ValueError(f"Повреждены субтитры {path.name}")
    return contents


def digest(stream, copy_to=None):
    checksum = hashlib.sha256()
    while block := stream.read(1024 * 1024):
        checksum.update(block)
        if copy_to is not None:
            copy_to.write(block)
    return checksum.hexdigest()


def directory_sha(files, directory):
    prefix = directory + "/"
    lines = (f"{hashlib.sha256(files[name]).hexdigest()}  {name[len(prefix):]}\n"
             for name in sorted(files) if name.startswith(prefix))
    return hashlib.sha256("".join(lines).encode()).hexdigest()


def datasets(files):
    result = {}
    for case in SCENARIOS:
        directory = f"{MODULE}/data/{case}"
        facts = {name: json.loads(files[f"{directory}/{name}.json"]) for name in ("before", "orders")}
        for name in ("client", "server"):
            lines = files[f"{directory}/{name}.jsonl"].splitlines()
            facts[name] = [json.loads(row) for row in lines]
        mismatch = next(differences(case, facts), None)
        if mismatch:
            raise ValueError(f"{case}, {mismatch['source']}, поле {mismatch['field']}")
        result[case] = {
            "path": directory, "sha256": directory_sha(files, directory),
            "expected": {
                "status": "PASS", "client": [row["result"] for row in facts["client"]],
                "server": [row["status"] for row in facts["server"]],
                "orderIds": [row["id"] for row in facts["orders"]],
            },
        }
    return result


def readme(kind, has_html, has_media):
    links = [f"# ИИ в разработке глазами инженера. М01\n\n{VERSION}"]
    if has_html:
        links.append("[Открыть модуль в браузере](index.html)")
    if kind != "review":
        links.append("[Первая лекция](modules/m01/lectures/l01.md) · "
                     "[Практикум](modules/m01/lab.md) · [Самопроверка](modules/m01/check.md)")
        links.append("[Запуск](start.md). Для чтения и работы с записями интернет не требуется. "
                     "При первой сборке Orders Maven Wrapper загружает Maven и зависимости.")
    else:
        links.append("Для запуска кода возьмите m01-start.zip.")
    if kind != "start":
        links.append("[Разбор](modules/m01/review.md) · "
                     "[Пример заполненной карточки](modules/m01/example.json)")
    if kind == "review":
        links.append("[Самопроверка](modules/m01/check.md) · [Практикум](modules/m01/lab.md)")
    if has_media:
        links.extend(f"[Видео {i}](media/{n}.mp4) · [Субтитры](media/{n}.vtt)"
                     for i, n in enumerate(LECTURES, 1))
    return ("\n\n".join(links) + "\n").encode()


def local_links(name, files):
    def adapt(match):
        label, target = match.groups()
        url = urlsplit(target)
        if url.scheme == "https" and url.path.endswith(".mp4"):
            video = "media/" + posixpath.basename(url.path)
            if video in files:
                return f"[{label}]({posixpath.relpath(video, posixpath.dirname(name))})"
        if url.scheme == "https" or not url.path:
            return match.group()
        path = posixpath.normpath(posixpath.join(posixpath.dirname(name), url.path))
        if path in files or any(key.startswith(path + "/") for key in files):
            return match.group()
        if path in REVIEW:
            return f"{label} (в архиве m01-review.zip)"
        if path in CODE:
            return f"{label} (в архиве m01-start.zip)"
        if path in {"course.md", "routes.md", "continue.md", "CONTRIBUTING.md"}:
            return f"{label} (в репозитории курса)"
        raise ValueError(f"Нет файла {path}, указанного в {name}")

    return re.sub(r"\[([^\]\n]+)\]\(([^)]+)\)", adapt, files[name].decode()).encode()


class OfflineHTML(HTMLParser):
    def __init__(self, names):
        super().__init__()
        self.names = names

    def handle_starttag(self, tag, attrs):
        for attr, value in attrs:
            if attr not in ("src", "href", "poster") or not value:
                continue
            url = urlsplit(value)
            if (value.startswith("#") or url.scheme == "data"
                    or (tag == "a" and url.scheme == "https")):
                continue
            if url.scheme or url.netloc or posixpath.normpath(url.path) not in self.names:
                raise ValueError(f"Недоступный ресурс в index.html ({tag} {attr})")


def extras(files, media, html):
    additions = {}
    if media:
        for n in LECTURES:
            video = media / f"{n}.mp4"
            if video.is_symlink() or not video.is_file():
                raise ValueError(f"Нет видео {video.name}")
            with video.open("rb") as stream:
                if stream.read(8)[4:] != b"ftyp":
                    raise ValueError(f"Файл {video.name} не похож на MP4")
            additions[f"media/{n}.mp4"] = video
            additions[f"media/{n}.vtt"] = files[f"{MODULE}/media/{n}.vtt"]
    if html:
        additions["index.html"] = read_text(html)
        parser = OfflineHTML(set(files) | set(additions) | {"README.md"})
        parser.feed(additions["index.html"].decode())
        parser.close()
    return additions


def archive(path, files):
    hashes = {}
    # Храним без сжатия. Видеофайлы уже сжаты, результат не зависит от версии zlib.
    with zipfile.ZipFile(path, "w") as bundle:
        for name, value in sorted(files.items()):
            entry = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = (0o100755 if name == "orders/mvnw" else 0o100644) << 16
            video = isinstance(value, Path)
            entry.file_size = value.stat().st_size if video else len(value)
            with value.open("rb") if video else io.BytesIO(value) as source:
                with bundle.open(entry, "w") as output:
                    hashes[name] = digest(source, output)
    with zipfile.ZipFile(path) as check:
        for name, expected in hashes.items():
            with check.open(name) as stream:
                if digest(stream) != expected:
                    raise ValueError(f"Контрольная сумма {name} не совпала")
    with path.open("rb") as output:
        return {"sha256": digest(output), "files": hashes}


def build(root, media=None, html=None):
    root = root.resolve()
    files = {}
    for name in CODE + LESSONS + REVIEW:
        path = root / name
        if path.resolve() != path:
            raise ValueError(f"Вместо {name} обнаружена ссылка")
        files[name] = read_text(path)
    if not isinstance(json.loads(files[f"{MODULE}/example.json"]), dict):
        raise ValueError("Неверный формат примера карточки")
    manifest = {
        "module": "m01", "version": VERSION,
        "directorySha256": "SHA256 of UTF-8 lines sorted by relative POSIX path: <file sha256>  <path>\\n",
        "sources": {name: directory_sha(files, name) for name in ("orders", "harness")},
        "checks": {"version": VERSION, "path": "evals", "sha256": directory_sha(files, "evals")},
        "datasets": datasets(files),
        "runtime": {
            "jdk": 21, "python": ">=3.11", "pythonDependencies": {}, "images": [],
            "reset": ["python3 course.py stop m01 ID", "python3 course.py start m01"],
        },
        "archives": {},
    }
    manifest["sources"]["warehouse"] = None
    manifest["sources"]["course.py"] = hashlib.sha256(files["course.py"]).hexdigest()
    optional = extras(files, media, html)
    dist = root / "dist"
    if dist.is_symlink():
        raise ValueError("Каталог dist не должен быть ссылкой")
    dist.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dist) as temp:
        stage = Path(temp)
        for kind, selection in [("start", CODE + LESSONS), ("review", LESSONS + REVIEW),
                                ("offline", CODE + LESSONS + REVIEW)]:
            selected = {name: files[name] for name in selection}
            if kind == "offline":
                selected.update(optional)
            selected["README.md"] = readme(kind, "index.html" in selected, "media/l01.mp4" in selected)
            for name in selected:
                if name.endswith(".md"):
                    selected[name] = local_links(name, selected)
            filename = f"m01-{kind}.zip"
            manifest["archives"][filename] = archive(stage / filename, selected)

        raw = json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        (stage / "manifest.json").write_bytes(raw.encode())
        sums = {key: value["sha256"] for key, value in manifest["archives"].items()}
        sums["manifest.json"] = hashlib.sha256(raw.encode()).hexdigest()
        lines = "".join(f"{sha}  {name}\n" for name, sha in sorted(sums.items()))
        (stage / "SHA256SUMS").write_bytes(lines.encode())
        for name in [*sums, "SHA256SUMS"]:
            (stage / name).replace(dist / name)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--media", type=Path, help="Каталог с l01.mp4 ... l05.mp4")
    cli.add_argument("--html", type=Path, help="Автономная страница index.html")
    args = cli.parse_args()
    try:
        build(ROOT, args.media, args.html)
    except (OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile) as error:
        cli.error(str(error))
    print(f"{VERSION} собран в dist/. Контрольные суммы в dist/SHA256SUMS.")
