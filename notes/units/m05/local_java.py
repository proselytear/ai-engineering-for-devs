"""Сборка копии исходников и съёмка HTTP-обмена, только по явной команде."""
from contextlib import contextmanager
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import time


def digest(data):
    return hashlib.sha256(data).hexdigest()


def sources(app):
    manifest = (app / "reference/start.sha256").read_text(encoding="utf-8")
    files = {}
    for entry in manifest.splitlines():
        checksum, name = entry.split("  ", 1)
        if (Path(name).is_absolute() or ".." in Path(name).parts
                or not (app / name).resolve().is_relative_to(app.resolve())):
            raise ValueError("Путь исходного файла выходит за пределы app.")
        data = (app / name).read_bytes().replace(b"\r\n", b"\n")
        if digest(data) != checksum:
            raise ValueError(f"{name} отличается от START. Используйте отдельную исходную копию.")
        files[name] = data
    return digest(manifest.encode()), files


def jar_path(work, key):
    return work / f"notes-{key[:12]}.jar"


def verify_jar(jar):
    stamp = jar.with_suffix(".sha256")
    if not jar.exists() and not stamp.exists():
        raise ValueError("Сборка ещё не создана. Выполните python3 units/m05/lab.py --build "
                         "или разберите запись без --live.")
    if not jar.is_file() or not stamp.is_file() or digest(jar.read_bytes()).encode() != stamp.read_bytes():
        raise ValueError(f"Сборка неполна или контрольная сумма не совпала. В .work/m05 "
                         f"переименуйте оставшиеся файлы этой сборки ({jar.name}, {stamp.name}), "
                         "затем выполните python3 units/m05/lab.py --build.")


def build(app, work):
    key, files = sources(app)
    work.mkdir(parents=True, exist_ok=True)
    jar = jar_path(work, key)
    if jar.exists() or jar.with_suffix(".sha256").exists():
        verify_jar(jar)
        print(f"Уже собрано и проверено. .work/m05/{jar.name}")
        return
    with tempfile.TemporaryDirectory(dir=work) as temp:
        dest = Path(temp)
        for name, data in files.items():
            path = dest / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        wrapper = "mvnw.cmd" if os.name == "nt" else "mvnw"
        (dest / wrapper).chmod(0o755)
        try:
            subprocess.run([str(dest / wrapper), "-B", "package"], cwd=dest,
                           check=True, timeout=1800)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("За 30 минут Maven не завершил сборку. Из notes/app выполните "
                               "./mvnw package и после BUILD SUCCESS повторите --build из notes.") from exc
        except subprocess.CalledProcessError as exc:
            raise RuntimeError("Сборка прервана. Проверьте JDK и первое сообщение об ошибке Maven выше. "
                               "При обрыве загрузки повторите --build. Кеш Maven сохранится.") from exc
        data = (dest / "target/notes-api-1.0.0.jar").read_bytes()
        with jar.open("xb") as stream:
            stream.write(data)
        with jar.with_suffix(".sha256").open("x", encoding="ascii") as stream:
            stream.write(digest(data))
    print(f"Собрано из START. .work/m05/{jar.name}")


@contextmanager
def server(jar):
    context = "/m05-" + secrets.token_hex(8)
    mapping = "org.springframework.web.servlet.mvc.method.annotation.RequestMappingHandlerMapping"
    command = ["java", "-jar", str(jar), "--server.address=127.0.0.1", "--server.port=0",
               f"--server.servlet.context-path={context}", "--spring.output.ansi.enabled=never",
               f"--logging.level.{mapping}=TRACE"]
    with tempfile.TemporaryDirectory(dir=jar.parent) as temp:
        log = Path(temp) / "spring.log"
        with log.open("wb") as stream:
            process = subprocess.Popen(command, cwd=temp, stdout=stream, stderr=subprocess.STDOUT)
            try:
                end = time.monotonic() + 40
                while time.monotonic() < end and process.poll() is None:
                    text = log.read_text(encoding="utf-8", errors="replace")
                    match = re.search(r"Tomcat started on port (\d+) \(http\) with context path '"
                                      + context + "'", text)
                    if match:
                        yield process, int(match[1]), context, log
                        return
                    time.sleep(0.1)
                raise RuntimeError("Нет подтверждения старта за 40 с. Проверьте java -version "
                                   "и возможность открыть локальный порт.")
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=6)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()


def exchange(instance, step):
    process, port, context, log = instance
    if process.poll() is not None:
        raise RuntimeError("Свой процесс остановлен до запроса.")
    offset = log.stat().st_size
    data = step["request"]
    body = None if data is None else json.dumps(data, ensure_ascii=False).encode()
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        client.request(step["method"], context + step["path"], body,
                       {"Content-Type": "application/json"})
        response = client.getresponse()
        raw = response.read()
    except (OSError, http.client.HTTPException) as exc:
        raise RuntimeError(f"Нет ответа на {step['step']}. Повторите обе серии.") from exc
    finally:
        client.close()
    with log.open("rb") as stream:
        stream.seek(offset)
        matches = re.findall(rb"Mapped to notes\.NotesController#(\w+)\(", stream.read())
    if len(matches) != 1:
        raise RuntimeError(f"{step['step']} | Нельзя однозначно определить обработчик по журналу.")
    row = {key: step[key] for key in ("step", "method", "path", "request")}
    row.update(handler=matches[0].decode(), status=response.status,
               response=json.loads(raw) if response.status in (200, 201) else None)
    print(f"{row['step']}  {row['method']} {row['path']}  #{row['handler']}  {row['status']}")
    return row


def capture(app, work, plans):
    key, _ = sources(app)
    jar = jar_path(work, key)
    verify_jar(jar)
    rows = []
    for plan in plans:
        with server(jar) as instance:
            for step in plan:
                row = exchange(instance, step)
                if step == plan[0] and (row["status"] != 200 or row["response"] != []):
                    raise ValueError("Серия остановлена. Начальный GET не вернул пустой список.")
                rows.append(row)
    with tempfile.NamedTemporaryFile(mode="w", dir=work, prefix="http-", suffix=".json",
                                     encoding="utf-8", delete=False) as out:
        json.dump(rows, out, ensure_ascii=False, indent=2)
        out.write("\n")
        path = Path(out.name)
    print(f"Запись двух серий в .work/m05/{path.name}")
    return path
