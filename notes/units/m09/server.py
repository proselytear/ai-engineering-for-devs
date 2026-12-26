"""Локальный MCP 2026-07-28. У инструмента один параметр, произвольных путей нет."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
FILES = {"B1": "harness/specs/B1.md", "B2": "harness/specs/B2.md"}
VERSION = "2026-07-28"
PREFIX = "io.modelcontextprotocol/"
TOOL = {
    "name": "read_spec",
    "description": "Прочитать текст одной редакции требования B по метке rev.",
    "inputSchema": {
        "type": "object", "required": ["rev"], "additionalProperties": False,
        "properties": {"rev": {"type": "string", "enum": list(FILES)}},
    },
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
}


def read_spec(arguments):
    rev = arguments.get("rev")
    if set(arguments) != {"rev"} or rev not in ("B1", "B2"):
        raise ValueError("Допустим только rev со значением B1 или B2")
    path = ROOT / FILES[rev]
    if path.resolve() != path or not path.is_file() or path.stat().st_size > 8192:
        raise ValueError("Нужен небольшой обычный файл в harness/specs")
    text = path.read_bytes().decode("utf-8")
    actual = text.partition(".")[0].removeprefix("# ")
    if not text.startswith(f"# {rev}. ") or actual != rev:
        raise ValueError("Заголовок документа не совпал с редакцией")
    return {"source": FILES[rev], "rev": actual, "text": text}


def dispatch(request):
    def error(code, message, **data):
        body = {"code": code, "message": message}
        if data:
            body["data"] = data
        return {**reply, "error": body}

    def complete(**fields):
        info = {PREFIX + "serverInfo": {"name": "notes-spec", "version": "1.0"}}
        return {**reply, "result": {"resultType": "complete", "_meta": info, **fields}}

    reply = {"jsonrpc": "2.0"}
    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
        return error(-32600, "Invalid Request")
    method = request.get("method")
    if not isinstance(method, str):
        return error(-32600, "Invalid Request")
    if "id" not in request:
        return None  # Уведомления не получают ответа.
    if type(request["id"]) not in (int, str):
        return error(-32600, "Invalid Request")
    reply["id"] = request["id"]
    params = request.get("params")
    meta = params.get("_meta") if isinstance(params, dict) else None
    if not isinstance(meta, dict) or not isinstance(meta.get(PREFIX + "clientCapabilities"), dict):
        return error(-32602, "Missing client capabilities")
    version = meta.get(PREFIX + "protocolVersion")
    if not isinstance(version, str):
        return error(-32602, "Missing protocol version")
    if version != VERSION:
        return error(-32022, "Unsupported protocol version", requested=version, supported=[VERSION])
    if method == "server/discover":
        return complete(supportedVersions=[VERSION], capabilities={"tools": {}})
    if method == "ping":
        return complete()
    if method == "tools/list":
        return complete(tools=[TOOL])
    if method != "tools/call":
        return error(-32601, "Method not found")
    if params.get("name") != TOOL["name"] or not isinstance(params.get("arguments"), dict):
        return error(-32602, "Expected read_spec with arguments")
    try:
        document = read_spec(params["arguments"])
    except (OSError, UnicodeError, RuntimeError):
        message = "Файл недоступен или повреждён"
    except ValueError as exc:
        message = str(exc)
    else:
        message = json.dumps(document, ensure_ascii=False)
        return complete(isError=False, content=[{"type": "text", "text": message}])
    return complete(isError=True, content=[{"type": "text", "text": message}])


if __name__ == "__main__":
    for line in sys.stdin.buffer:
        try:
            response = dispatch(json.loads(line.decode("utf-8")))
        except (ValueError, RecursionError):
            response = {"jsonrpc": "2.0", "error": {"code": -32700, "message": "Parse error"}}
        if response is not None:
            line = json.dumps(response, ensure_ascii=False).encode("utf-8", "backslashreplace")
            sys.stdout.buffer.write(line + b"\n")
            sys.stdout.buffer.flush()
