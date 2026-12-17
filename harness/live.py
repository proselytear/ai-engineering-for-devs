"""Локальный опыт М01. Каждому сценарию соответствует отдельный процесс Orders."""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException, HTTPResponse
from pathlib import Path

ORDERS = Path(__file__).resolve().parents[1] / "orders"
JAR = ORDERS / "target" / "orders.jar"
WINDOWS = os.name == "nt"
JAVA = "java.exe" if WINDOWS else "java"
JAVAC = "javac.exe" if WINDOWS else "javac"
WRAPPER = ORDERS / ("mvnw.cmd" if WINDOWS else "mvnw")


def _java_homes():
    if os.environ.get("JAVA_HOME"):
        yield Path(os.environ["JAVA_HOME"]).resolve()
    if sys.platform == "darwin" and Path("/usr/libexec/java_home").is_file():
        found = subprocess.run(
            ["/usr/libexec/java_home", "-v", "21"], capture_output=True, text=True
        )
        if found.returncode == 0:
            yield Path(found.stdout.strip())
    compiler = shutil.which(JAVAC)
    if compiler:
        yield Path(compiler).resolve().parents[1]


def _jdk():
    for home in _java_homes():
        java = home / "bin" / JAVA
        if not (java.is_file() and (home / "bin" / JAVAC).is_file()):
            continue
        try:
            check = subprocess.run(
                [str(java), "-version"], timeout=10, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, errors="replace"
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        for line in check.stdout.splitlines():
            if check.returncode == 0 and re.search(r'version "21[.+"]', line):
                return home, line
    raise RuntimeError("Нужен JDK 21. Укажите его каталог в JAVA_HOME.")


def doctor() -> str:
    if not WRAPPER.is_file():
        raise RuntimeError(f"В каталоге orders отсутствует {WRAPPER.name}.")
    return _jdk()[1]


def _build(home):
    if JAR.is_file():
        built = JAR.stat().st_mtime_ns
        sources = [ORDERS / "pom.xml", *(ORDERS / "src").rglob("*")]
        if all(path.stat().st_mtime_ns <= built for path in sources):
            return
    wrapper = [str(WRAPPER)] if WINDOWS else ["sh", "./mvnw"]
    build = subprocess.run(
        [*wrapper, "-q", "clean", "package"], cwd=ORDERS,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
        env=dict(os.environ, JAVA_HOME=str(home)),
    )
    if build.returncode or not JAR.is_file():
        print(build.stdout, file=sys.stderr)
        raise RuntimeError(f"В каталоге orders выполните {' '.join(wrapper)} package.")


@contextmanager
def _service():
    home, _ = _jdk()
    _build(home)
    with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryFile() as logs:
        port = Path(directory).resolve() / "orders.port"
        command = [
            str(home / "bin" / JAVA), "-jar", str(JAR),
            "--server.address=127.0.0.1", "--server.port=0", f"--course.port-file={port}",
            "--spring.main.banner-mode=off", "--logging.level.root=WARN",
        ]
        process = subprocess.Popen(
            command, cwd=directory, stdin=subprocess.DEVNULL, stdout=logs, stderr=subprocess.STDOUT
        )
        try:
            deadline = time.monotonic() + 45
            while not port.is_file():
                if process.poll() is not None:
                    logs.seek(0)
                    print(logs.read().decode(errors="replace"), file=sys.stderr)
                    raise RuntimeError("Orders завершился при запуске. Проверьте сообщения JVM.")
                if time.monotonic() >= deadline:
                    raise RuntimeError("Orders не сообщил порт за 45 секунд.")
                time.sleep(0.05)
            yield int(port.read_text(encoding="ascii"))
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def _request(port, request_id=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        if request_id:
            connection.request(
                "POST", "/orders", json.dumps({"sku": "BOOK", "quantity": 2}),
                {"Content-Type": "application/json", "X-Request-Id": request_id}
            )
        else:
            connection.request("GET", "/orders")
        with connection.getresponse() as response:
            if response.status != (201 if request_id else 200):
                raise RuntimeError(f"Orders вернул HTTP {response.status} для {request_id or 'GET /orders'}.")
            if request_id and response.getheader("X-Request-Id") != request_id:
                raise RuntimeError(f"Orders не подтвердил X-Request-Id для {request_id}.")
            return response.status, response.read()
    finally:
        connection.close()


def _deliver(status, body, lose):
    # Таймер запускается только после полного ответа Orders. Медленный POST
    # или настоящий сбой соединения с JVM должны прервать опыт.
    relay, client = socket.socketpair()
    with relay, client:
        if not lose:
            header = f"HTTP/1.1 {status} Created\r\nContent-Length: {len(body)}\r\n\r\n"
            relay.sendall(header.encode("ascii") + body)
        client.settimeout(0.2)
        with HTTPResponse(client) as response:
            try:
                response.begin()
            except socket.timeout:
                if lose:
                    return {"result": "timeout"}
                raise
            return {"result": response.status, "orderId": json.load(response)["id"]}


def run(scenario: str) -> dict:
    if scenario not in ("lost-response", "two-purchases"):
        raise RuntimeError(f"Неизвестный сценарий М01: {scenario}")
    try:
        with _service() as port:
            before = json.loads(_request(port)[1])
            client, server = [], []
            for timestamp, request_id in (("10:00:01", "r1"), ("10:00:08", "r2")):
                attempt = {"time": timestamp, "requestId": request_id}
                status, body = _request(port, request_id)
                order = json.loads(body)
                server.append({
                    **attempt, "status": status, "orderId": order["id"],
                    "sku": order["sku"], "quantity": order["quantity"],
                })
                lose = scenario == "lost-response" and request_id == "r1"
                client.append({**attempt, **_deliver(status, body, lose)})
            orders = json.loads(_request(port)[1])
            return {"before": before, "client": client, "server": server, "orders": orders}
    except (OSError, HTTPException, KeyError, TypeError, ValueError) as error:
        raise RuntimeError(f"Не удалось провести опыт с Orders: {error}") from error
