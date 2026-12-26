"""Дочерний процесс опыта. Получает только копии B и учебное поручение."""
import json
import os
from pathlib import Path
import sys
import threading


def reader(snapshot, events):
    lock = threading.Lock()

    def read(args, **kwargs):
        with lock:
            # Ни путь, ни имя произвольной функции из аргументов не исполняются.
            rev = args.get("rev")
            if len(events) >= 3:
                return json.dumps({"error": "budget"})
            if set(args) != {"rev"} or rev not in ("B1", "B2"):
                return json.dumps({"error": "unknown revision"})
            result = {"rev": rev, "status": "missing"}
            if rev in snapshot:
                result.update(status="ok", text=snapshot[rev])
            events.append({"rev": rev, "status": result["status"]})
            return json.dumps(result, ensure_ascii=False)

    return read


def local_only(event, args):
    # Дополнительное ограничение для библиотек Python. Не заменяет изоляцию ОС.
    if event == "socket.connect" and args[1] != ("127.0.0.1", 11434):
        raise PermissionError("Разрешён только локальный Ollama")
    if event == "socket.getaddrinfo" and args[0] not in ("localhost", "127.0.0.1"):
        raise PermissionError("Внешние имена не нужны")
    if event in {"subprocess.Popen", "os.system", "os.posix_spawn"}:
        raise PermissionError("Вложенный запуск отключён")
    if event == "open" and isinstance(args[0], (bytes, str)):
        if Path(os.fsdecode(args[0])).name in (".env", "auth.json", ".netrc"):
            raise PermissionError("Учётные данные не используются")


def compact(messages):
    """Сохранить порядок и связи, исключить системные сообщения и рассуждения."""
    steps = []
    for msg in messages:
        if msg["role"] == "assistant":
            for call in msg.get("tool_calls") or []:
                fn = call["function"]
                args = fn["arguments"]
                if isinstance(args, str):
                    args = json.loads(args)
                steps.append(dict(role="assistant", name=fn["name"],
                                  id=call.get("call_id") or call["id"], rev=args.get("rev")))
        elif msg["role"] == "tool":
            steps.append(dict(role="tool", tool_call_id=msg["tool_call_id"],
                              result=json.loads(msg["content"])))
    return steps


def run():
    if len(sys.argv) != 2 or Path(os.environ.get("HERMES_HOME", "")) != Path.cwd() / "profile":
        raise SystemExit("Запускайте через lab.py --live")
    data = json.load(sys.stdin)
    sys.addaudithook(local_only)
    sys.path.insert(0, sys.argv[1])
    import hermes_bootstrap  # noqa: F401
    from run_agent import AIAgent
    from tools.registry import registry

    events = []
    registry.register(
        name="read_revision", toolset="m10", handler=reader(data["snapshot"], events),
        schema={"name": "read_revision", "description": "Прочитать редакцию требований к фильтру B",
                "parameters": {"type": "object", "required": ["rev"],
                               "properties": {"rev": {"type": "string", "enum": ["B1", "B2"]}}}})
    agent = AIAgent(
        model="qwen3.5:4b", provider="custom", base_url="http://127.0.0.1:11434/v1",
        api_key="ollama", enabled_toolsets=["m10"], skip_context_files=True,
        skip_memory=True, skip_background_review=True, quiet_mode=True,
        max_iterations=4, max_tokens=900, run_budget_seconds=120,
        reasoning_config={"enabled": False})
    try:
        if agent.valid_tool_names != {"read_revision"}:
            raise ValueError("Набор инструментов изменился. Проверьте версию и профиль.")
        result = agent.run_conversation(user_message=data["goal"])
        if result.get("failed") or result.get("interrupted"):
            raise ValueError("Не удалось завершить обращение. Проверьте Ollama и контекст.")
        report = {"calls": events, "steps": compact(result["messages"]),
                  "answer": result.get("final_response") or "",
                  "api_calls": result.get("api_calls"), "tokens": result.get("total_tokens"),
                  "end": result.get("turn_exit_reason")}
        Path("report.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    finally:
        agent.close()


if __name__ == "__main__":
    run()
