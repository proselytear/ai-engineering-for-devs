"""Одинаковый ответ проходит через две версии передачи результата в Hooks.review."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from harness import Hooks, decision, read_spec, run
from units.m18.telemetry import local_tracer, operation


DATA = 'id, title, body: (1, "Java", "java"), (2, "my  java", ""), (3, "CLI", "java"), (4, "javascript", "").'
QUESTION = DATA + " Укажите также id по порядку для GET /notes?q=java."
REPLIES = {
    "B": "По B1 без q вернутся все, пустой q даст 400. «С учётом регистра» исключает Java. Для java жду [2, 4].",
    "A": "По A1 жду 400. Пустой результат после удаления крайних пробелов исключает запись нового тела.",
}


def digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def make_packet(result, checksum, template):
    packet = dict(answer=result["answer"], spec_rev=result["spec_rev"],
                  source=result["source"], sha256=checksum)
    if template == "lost":
        del packet["source"]
    elif template == "no_revision":
        del packet["spec_rev"]
    elif template == "no_digest":
        del packet["sha256"]
    elif template == "wrong":
        packet["source"] = "harness/specs/B2.md"
    elif template == "stale":
        packet["sha256"] = "0" * 64
    elif template == "revision":
        packet["spec_rev"] = "B2"
    return packet


def snapshot(result, options, start, seen):
    """Сравниваем только параметры воспроизведения. Запускать код из файла снимка нельзя."""
    rules = "harness/start/rules.py" if options.student else "harness/rules.py"
    files = ["harness/runtime.py", rules, "units/m18/lab.py"]
    if options.guard:
        files.append("units/m18/guard.py")
    data = {k: result[k] for k in ("feature_trace_id", "task_id", "spec_rev", "profile", "version")}
    data.update(template="full", python=sys.version.split()[0], prompt_sha256=seen["prompt"],
                source=seen["link"], source_sha256=seen["sha256"], reply_sha256=seen["answer"],
                role=start["role"], budget=start["budget"], recipient=start["recipient"],
                model=start["model"] if options.live else "replay",
                files={p: sha256((ROOT / p).read_bytes()).hexdigest() for p in files})
    folder = ROOT / ".work" / "m18" / "runs"
    if options.restore:
        path = folder / (options.restore + ".profile.json")
        require(path.is_file() and not path.is_symlink(), "Нужен снимок успешной попытки full с --keep.")
        expected = json.loads(path.read_text(encoding="utf-8"))
        require(isinstance(expected, dict), "Неверный формат снимка.")
        changed = sorted(k for k in data if expected.get(k) != data[k])
        require(not changed, "Параметры изменились. Сверьте " + ", ".join(changed))
        print("Профиль и контрольный обмен совпали с", options.restore)
    if options.keep:
        path = folder / (result["run_id"] + ".profile.json")
        with path.open("x", encoding="utf-8") as out:
            json.dump(data, out, ensure_ascii=False, indent=2)


def attempt(feature, template, options, tracer, work):
    approved = decision(feature)
    seen = {}

    def read(rev):
        with operation(tracer, "spec.read") as info:
            document = read_spec(rev)
            seen.update(document=document, sha256=digest(document))
            info.update(spec_rev=rev, sha256=seen["sha256"])
            return document

    def model(req):
        with operation(tracer, "model.ollama" if options.live else "model.replay") as info:
            block = f"Источник {approved['source']}\n{seen['document']}"
            present = block in req["text"] and (feature != "B" or QUESTION in req["text"])
            seen.update(present=present, prompt=digest(req["text"]))
            info.update(run_id=req["run_id"], source_in_input=present, prompt_sha256=seen["prompt"])
            require(present and req["recipient"] == "local", "Неверный вход модели")
            if options.live:
                from harness.runtime import ollama
                info["requested_model"] = req["model"]
                return ollama(req)
            return REPLIES[feature]

    def review(result):
        with operation(tracer, "review.packet") as info:
            packet = make_packet(result, seen["sha256"], template)
            link = packet.get("source", "(нет)")
            seen.update(link=link, answer=digest(packet["answer"]), revision=packet.get("spec_rev", "(нет)"),
                        matches=packet.get("sha256") == approved["sha256"])
            if options.guard:
                from units.m18.guard import allow
                accepted = allow(packet.copy(), approved.copy()) is True
            else:
                # Для разбора записи у нас есть полная карточка из независимого реестра.
                accepted = packet == dict(approved, answer=result["answer"])
            info.update(template=template, source=link, packet_rev=seen["revision"],
                        digest_matches=seen["matches"], accepted=accepted)
            return accepted

    hooks = Hooks(read=read, model=model, review=review,
                  retrieve=(lambda _: QUESTION) if feature == "B" else None)
    with operation(tracer, "harness.run") as root:
        result = run(feature, task_id=f"{feature}-review", profile=options.profile,
                     hooks=hooks, live=options.live, student=options.student, work=work)
        root.update({k: result[k] for k in ("feature_trace_id", "spec_rev", "task_id",
                                             "run_id", "profile", "version", "status", "reason")})
        root.update(harness_trace_id=result["trace_id"], template=template,
                    gate="guard.py" if options.guard else "reference",
                    rules="student" if options.student else "reference")
    events = [json.loads(row) for row in Path(result["log"]).read_text(encoding="utf-8").splitlines()]
    by_name = {row["event"]: row for row in events}
    print(f"{feature}/{result['spec_rev']} task={result['task_id']} run_id={result['run_id']} "
          f"harness_trace_id={result['trace_id']} {result['profile']} v{result['version']} "
          f"{template}: source={seen.get('link', '?')} packet_rev={seen.get('revision', '?')} "
          f"digest_matches={seen.get('matches', '?')} {result['status']}/{result['reason']}")
    if options.keep:
        print(result["log"])
    expected = ("ok", "complete") if template == "full" else ("denied", "review")
    require((result["status"], result["reason"]) == expected,
            f"{template}: ожидали {'/'.join(expected)}. Проверьте причину и границу передачи.")
    require(result["reads"] == result["sends"] == 1 and seen.get("present")
            and seen["sha256"] == approved["sha256"] == by_name["read_finished"]["sha256"]
            and seen["prompt"] == by_name["send_started"]["sha256"]
            and by_name["reply"]["source"] == approved["source"]
            and all(row["run_id"] == result["run_id"] for row in events),
            "Нет согласованного свидетельства чтения, входа модели и ответа")
    if template == "full":
        if options.keep or options.restore:
            snapshot(result, options, by_name["start"], seen)
        print(f"  input_sha256={seen['prompt']} source_sha256={seen['sha256']}")
        print("  Ответ:", json.dumps(result["answer"], ensure_ascii=False))
    return result["run_id"], (seen["prompt"], seen["answer"])


def experiment(options, tracer, work):
    if options.live or options.restore is not None:
        attempt("B", "full", options, tracer, work)
        print("Рабочий шаблон full.", "Живой ответ." if options.live else "Запись.",
              "Проверьте содержание вручную.")
        return
    for feature in ("B", "A") if options.guard else ("B",):
        faults = ["lost", "no_revision", "no_digest", "wrong", "stale", "revision"] if options.guard else [options.fault]
        ids, pairs = set(), set()
        for template in ["full", *faults, "full"]:
            run_id, pair = attempt(feature, template, options, tracer, work)
            ids.add(run_id)
            pairs.add(pair)
        require(len(ids) == len(faults) + 2 and len(pairs) == 1,
                "Нужны разные попытки при одном входе и одном ответе")
    print("OK. Передача проверена на записи. Решение о поведении приложения остаётся за вами.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fault", choices=("lost", "no_revision", "no_digest", "wrong", "stale", "revision"))
    mode.add_argument("--restore", nargs="?", const="", metavar="RUN_ID",
                      help="только full, с номером попытки также проверить совпадение снимка")
    mode.add_argument("--live", action="store_true", help="один вызов локальной Ollama")
    parser.add_argument("--guard", action="store_true", help="подключить своё правило из guard.py")
    parser.add_argument("--student", action="store_true", help="использовать правила М11 из harness/start")
    parser.add_argument("--profile", choices=("manual", "auto"), default="manual")
    parser.add_argument("--otel", action="store_true", help="спаны SDK в терминал")
    parser.add_argument("--keep", action="store_true", help="сохранить журналы Harness")
    options = parser.parse_args()
    if options.guard and options.fault:
        parser.error("--guard уже проверяет все подмены")
    if options.restore and not re.fullmatch(r"[a-f0-9]{32}", options.restore):
        parser.error("Нужен run_id из 32 шестнадцатеричных цифр.")
    options.fault = options.fault or "lost"
    with local_tracer(options.otel) as tracer:
        folder = ROOT / ".work" / "m18"
        if options.keep:
            experiment(options, tracer, folder)
        else:
            with TemporaryDirectory(dir=folder if folder.is_dir() else None) as work:
                experiment(options, tracer, Path(work))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, ImportError, KeyError, TypeError, RuntimeError) as err:
        sys.exit(f"Стоп. {err}")
