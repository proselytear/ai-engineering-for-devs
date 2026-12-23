import argparse
import json
from pathlib import Path

from . import context, metrics, sessions
from .messages import compare_calls


def render(value):
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def demo(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if any(directory.iterdir()):
        raise ValueError("Укажите пустой либо новый каталог для опыта")
    traces = sessions()
    cases = {
        "identifier": context(mode="identifier"),
        "vector": context(mode="vector"),
        "hybrid": context(),
        "without-rule": context(exclude=["rule"]),
        "without-run": context(exclude=["run"]),
        "without-entry": context(exclude=["entry"]),
        "viewer": context(role="viewer"),
        "no-policy": context(policy=False),
        "small-window": context(window=250),
    }
    relevant = {"entry", "rule", "run"}
    result = {key: metrics(cases[key]["hits"], relevant)
              for key in ("identifier", "vector", "hybrid")}
    comparison = compare_calls(directory)
    outputs = {"sessions": traces, "context": cases, "metrics": result, "calls": comparison}
    for name, value in outputs.items():
        (directory / f"{name}.json").write_text(render(value), encoding="utf-8")
    return {"reports": [f"{name}.json" for name in outputs],
            "recorded_sessions": len(traces["traces"]),
            "live_reads": len(comparison["effects"]), "same_view": comparison["same"]}


def main():
    parser = argparse.ArgumentParser(description="Сравнение контекста и вызовов инструментов")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("demo")
    run.add_argument("directory", type=Path)
    search = commands.add_parser("search")
    search.add_argument("--mode", choices=["identifier", "vector", "hybrid", "none"], default="hybrid")
    search.add_argument("--role", choices=["engineer", "viewer"], default="engineer")
    search.add_argument("--no-policy", dest="policy", action="store_false")
    search.add_argument("--exclude", action="append", default=[])
    search.add_argument("--identifier")
    search.add_argument("--limit", type=int, default=3)
    search.add_argument("--window", type=int, default=320)
    search.add_argument("--reserve", type=int, default=80)
    args = vars(parser.parse_args())
    try:
        if args.pop("command") == "demo":
            report = demo(**args)
        else:
            report = context(**args)
    except (ValueError, RuntimeError, OSError) as exc:
        parser.error(str(exc))
    print(render(report), end="")


if __name__ == "__main__":
    main()
