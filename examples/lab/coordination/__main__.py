import argparse
import json
from pathlib import Path

from . import load, run
from .economics import MODES, compare_groups


def demo(directory):
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    if any(directory.iterdir()):
        raise ValueError("Укажите пустой либо новый каталог")
    observations = {mode: run(directory / mode, mode) for mode in MODES}
    costs = compare_groups(load("economics.json"), observations)
    for name, result in (("observed", observations), ("synthetic", costs)):
        (directory / f"{name}.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n",
                                              encoding="utf-8")
    if not costs["matched"]["comparable"] or costs["mismatched"]["comparable"]:
        raise RuntimeError("Проверьте условия сравнения")
    return dict(observed={mode: {key: v[key] for key in ("elapsed_ns", "passed", "stale_accepted")}
                          for mode, v in observations.items()},
                synthetic=costs["matched"], rejected=costs["mismatched"])


def main():
    parser = argparse.ArgumentParser(description="Сравнение трёх схем работы")
    parser.add_argument("command", choices=["demo"])
    parser.add_argument("directory", type=Path)
    try:
        report = demo(parser.parse_args().directory)
    except (ValueError, RuntimeError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
