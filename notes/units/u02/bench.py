"""Замер на собственном локальном llama-server. Без --live сервер не стартует."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import platform
import re
import secrets
import socket
import subprocess
import sys
import tempfile
from threading import Barrier, BrokenBarrierError
from time import monotonic, sleep

sys.dont_write_bytecode = True
import lab
from lab import require

ENV = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL") if k in os.environ}
MIB = 1024 ** 2
SLOT = 2048
THREADS = 2


def tokenize(model, text):
    # Локальный процесс с тем же GGUF. До разрешения send серверу текст не передаётся.
    started = monotonic()
    proc = subprocess.run(["llama-tokenize", "--offline", "-m", str(model), "--ids",
                           "-p", text, "-dev", "none", "-ngl", "0"], env=ENV,
                          capture_output=True, timeout=60, check=True)
    ids = json.loads(proc.stdout)
    require(ids and all(type(i) is int and i >= 0 for i in ids), "Не удалось получить номера токенов.")
    return {"text": text, "ids": ids, "prepare_ms": round((monotonic() - started) * 1000, 3)}


def api(port, key, path, body=None, stream=False):
    conn = HTTPConnection("127.0.0.1", port, timeout=60)
    start = monotonic()
    try:
        conn.request("POST" if body else "GET", path, json.dumps(body) if body else None,
                     {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        response = conn.getresponse()
        require(response.status == 200, f"{path} вернул HTTP {response.status}.")
        if not stream:
            return json.loads(response.read())
        text, first, visible = "", None, None
        arrivals = []
        for line in response:
            elapsed = round((monotonic() - start) * 1000, 3)
            require(elapsed < 90000, "Истёк срок выдачи.")
            if not line.startswith(b"data:"):
                continue
            row = json.loads(line[5:])
            if row.get("tokens"):
                arrivals.append([elapsed, row["tokens"]])
            if row.get("tokens") and first is None:
                # Один id в первом событии нужен для отдельного измерения TTFT.
                first = elapsed if len(row["tokens"]) == 1 else -1
            if row.get("content") and visible is None:
                visible = elapsed
            text += row.get("content", "")
            if row.get("stop"):
                timing = row["timings"]
                n = row["tokens_predicted"]
                return dict(answer=text, out=n, ttft_ms=first if first != -1 else None,
                            text_ms=visible, total_ms=elapsed, slot=row["id_slot"],
                            arrivals=arrivals,
                            prompt_n=timing["prompt_n"], prefill_ms=timing["prompt_ms"],
                            decode_ms=timing["predicted_ms"], truncated=row["truncated"])
        raise ValueError("Поток оборвался до итоговой записи.")
    finally:
        conn.close()


def finish(process):
    """Пиковый RSS именно процесса сервера. Токенизатор работал отдельно."""
    process.terminate()
    deadline = monotonic() + 6
    while True:
        pid, status, usage = os.wait4(process.pid, os.WNOHANG)
        if pid:
            process.returncode = os.waitstatus_to_exitcode(status)
            scale = 1 if sys.platform == "darwin" else 1024
            return round(usage.ru_maxrss * scale / MIB, 4)
        if monotonic() >= deadline:
            process.kill()
        sleep(.05)


@contextmanager
def local_server(model, folder, report):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    key = secrets.token_hex(24)
    args = ["llama-server", "--offline", "--host", "127.0.0.1", "--port", str(port),
            "--api-key", key, "-m", str(model), "-ngl", "0", "-dev", "none", "--fit", "off",
            "-t", str(THREADS), "-tb", str(THREADS), "-np", "2", "-c", str(2 * SLOT),
            "--no-kv-unified", "-ctk", "f16", "-ctv", "f16", "--perf", "-lv", "4",
            "--no-ui", "--no-cache-prompt", "--no-context-shift"]
    with tempfile.TemporaryFile(dir=folder) as log:
        process = subprocess.Popen(args, env=ENV, stdout=log, stderr=log)
        try:
            until = monotonic() + 90
            while monotonic() < until:
                require(process.poll() is None, "Сервер остановился. Проверьте GGUF и версию llama-server.")
                try:
                    if api(port, key, "/health").get("status") == "ok":
                        break
                except (OSError, ValueError, HTTPException):
                    pass
                sleep(.1)
            else:
                raise ValueError("Сервер не запустился за 90 с.")
            meta = api(port, key, "/v1/models")["data"][0]["meta"]
            slots = api(port, key, "/slots")
            require(len(slots) == 2 and all(s["n_ctx"] == SLOT for s in slots),
                    "Нужны два независимых слота по 2048 позиций.")
            report.update(server=api(port, key, "/props").get("build_info"), meta=meta,
                          slot=SLOT, cpu_threads=THREADS, system=[platform.system(), platform.machine()])
            yield port, key
        finally:
            if process.returncode is None:
                report["peak_mib"] = finish(process)
        log.seek(0)
        lines = log.read().decode(errors="replace")
        for field in ("n_layer", "n_head_kv", "n_embd_head_k", "n_embd_head_v"):
            m = re.search(r"\b" + field + r"\s*=\s*(\d+)", lines)
            require(m, f"В журнале нет {field}. Проверьте версию сервера.")
            report[field] = int(m[1])
        pool = re.search(r"KV buffer size\s*=\s*([\d.]+) MiB", lines)
        report["pool_mib"] = float(pool[1]) if pool else None
        # Каждый запрос в опыте использует одно продолжение. Границы берём из журнала.
        report["slot_events"] = [[int(i), "start" if action=="processing task" else "end"]
                                 for i, action in re.findall(
                                     r"slot\s+\S+: id\s+(\d+) \| task\s+\d+ \| (processing task|stop processing)", lines)]


def batch(options, service, inputs, kind, size, queries, rule, repeat):
    barrier = Barrier(len(queries), timeout=10)
    reserve = lab.DATA["reserve"][kind]

    def one(q):
        item = inputs[f"{kind}-{size}-{q}"]
        count = len(item["ids"])
        label = kind == "label"
        grammar = 'root ::= "Y" | "N"' if label else (
            'root ::= "[" (id ("," id)? ("," id)? ("," id)?)? "]"\nid ::= [1-4]')
        record = {"q": q, "n": count, "reserve": reserve}
        body = dict(prompt=item["ids"], stream=True, temperature=0, grammar=grammar,
                    n_predict=reserve, cache_prompt=False, return_tokens=True, seed=17)

        def generate():
            barrier.wait()
            record.update(api(*service, "/completion", body, stream=True))
            return record["answer"]

        result = lab.dispatch(options.work, f"u02-{kind}-{size}-{q}", item["text"],
                              count, reserve, options.cap, rule, generate)
        if result["status"] != "ok":
            barrier.abort()
        require(result["sends"] == 1 and "total_ms" in record,
                f"Нет замера для {kind}/{q}. Состояние {result['reason']}, отправок {result['sends']}.")
        record.update(run_id=result["run_id"], trace_id=result["trace_id"],
                      task_id=result["task_id"], status=result["status"], sends=result["sends"])
        return record

    with ThreadPoolExecutor(max_workers=len(queries)) as workers:
        rows = list(workers.map(one, queries))
    return dict(task=kind, size=size, clients=len(queries), repeat=repeat, rows=rows)


def measure(options):
    require(sys.platform.startswith(("linux", "darwin")), "Для измерения RSS нужен Linux или macOS.")
    require(1 <= options.cap <= SLOT, "Лимит должен быть от 1 до 2048.")
    lab.b1()
    rule = lab.load_rule(options.work, options.student)
    lab.check_rule(rule)
    model = options.live.resolve(strict=True)
    require(model.is_file() and model.suffix.lower() == ".gguf", "Нужен локальный GGUF.")
    with model.open("rb") as fp:
        require(fp.read(4) == b"GGUF", "Файл не является GGUF.")
        fp.seek(0)
        digest = hashlib.file_digest(fp, "sha256").hexdigest()
    report = dict(sha256=digest, file_bytes=model.stat().st_size, template=options.template,
                  feature_trace_id="B", spec_rev="B1", repeats=options.repeats,
                  cap=options.cap, inputs={}, batches=[])
    options.work.mkdir(exist_ok=True, parents=True)
    dest = options.work / (options.name + ".json")
    require(not dest.exists(), "Сохраните прежний отчёт и укажите другое --name.")
    queries = lab.DATA["queries"]
    plan = []
    for kind in ("label", "ids"):
        for size in ("short", "long"):
            for q in queries:
                key = f"{kind}-{size}-{q}"
                item = tokenize(model, lab.prompt(kind, q, size, options.template))
                report["inputs"][key] = item
                count, reserve = len(item["ids"]), lab.DATA["reserve"][kind]
                if not rule(count, reserve, options.cap) or count + reserve > options.cap:
                    def forbidden():
                        raise RuntimeError("Нарушена остановка до вызова")
                    result = lab.dispatch(options.work, "u02-block", item["text"], count,
                                          reserve, options.cap, rule, forbidden)
                    require(result["sends"] == 0 and result["status"] == "denied", "Ошибка защиты.")
                    raise ValueError(f"{key}: {count} + {reserve} > {options.cap}. Отправок 0. Сервер не запущен.")
            plan.extend((kind, size, qs) for qs in ([queries[0]], [queries[1]], queries))

    with local_server(model, options.work, report) as service:
        # Прогрев не входит в сравнение. Фиксируем отдельно, для него тоже нужен допуск.
        report["warmup"] = batch(options, service, report["inputs"], "ids", "short",
                                 [queries[0]], rule, 0)
        for rep in range(1, options.repeats + 1):
            for kind, size, qs in plan:
                report["batches"].append(batch(options, service, report["inputs"], kind,
                                               size, qs, rule, rep))
    with dest.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
        file.write("\n")
    print(f"Замер сохранён в {dest}. Проверьте пригодность ответов отдельно.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", required=True, type=Path, metavar="MODEL.gguf")
    parser.add_argument("--template", choices=("chatml", "plain"), default="plain")
    parser.add_argument("--work", type=Path, default=lab.WORK)
    parser.add_argument("--student", action="store_true")
    parser.add_argument("--name", required=True, help="имя нового отчёта без расширения")
    parser.add_argument("--cap", type=int, default=SLOT)
    parser.add_argument("--repeats", type=int, choices=range(1, 6), default=1)
    args = parser.parse_args()
    require(re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", args.name), "Проверьте имя отчёта.")
    measure(args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, IndexError, NotImplementedError, SyntaxError,
            subprocess.SubprocessError, BrokenBarrierError, HTTPException) as exc:
        sys.exit(f"Замер остановлен. {exc}")
