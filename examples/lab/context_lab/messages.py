"""Parse one saved tools/call exchange. No transport or MCP server is assumed."""
import json

from product import Lab
from runner import Harness, config

from . import load


def read_pair(pair):
    req, resp = pair["request"], pair["response"]
    if (req["jsonrpc"] != "2.0" or resp["jsonrpc"] != "2.0"
            or req["method"] != "tools/call" or type(req["id"]) not in (int, str)
            or type(req["id"]) is not type(resp["id"]) or req["id"] != resp["id"]
            or "error" in resp or resp["result"].get("isError", False) is not False):
        raise ValueError("Неверная пара сообщений")
    params = req["params"]
    args = params["arguments"]
    if (params["name"] != "read_run" or set(args) != {"run"}
            or type(args["run"]) is not str):
        raise ValueError("Неизвестный инструмент или аргумент")
    proposal = {"tool": "ci.read", "run": args["run"]}
    if proposal != pair["direct"]:
        raise ValueError("Прямой запрос отличается")
    blocks = resp["result"]["content"]
    if not blocks or any(b["type"] != "text" or type(b["text"]) is not str for b in blocks):
        raise ValueError("Для этого примера нужны текстовые блоки")
    response = json.loads(blocks[0]["text"])
    if response["run"] != proposal["run"] or response["state"] not in ("queued", "running", "cancelled"):
        raise ValueError("Ответ относится к другой сборке или отсутствует её состояние")
    return proposal, response


def compare_calls(directory):
    pair = load("mcp.json")
    proposal, recorded = read_pair(pair)
    service = Lab(directory / "ci.sqlite")
    gateway = Harness(directory, task="mcp", settings=config(limit=2, tools=["ci.read"]), service=service)
    calls = [gateway.call(pair["direct"], actor="direct"),
             gateway.call(proposal, actor="from-record")]
    if any(entry["status"] != "ok" or entry["result"]["status"] != 200 for entry in calls):
        raise RuntimeError("Не удалось прочитать состояние")
    views = [{key: entry["result"][key] for key in ("run", "state")} for entry in calls]
    actual = service.snapshot()
    return dict(saved_messages=pair, live_calls=calls, effects=gateway.effects(),
                views=views, same=views[0] == views[1] == recorded,
                service_events=actual["journal"], state=actual["state"])
