"""Разбор серий bench.py без сервера. Прогрев исключён из задержек."""
import argparse
from collections import defaultdict
from math import isfinite
from pathlib import Path
from statistics import median
import sys

sys.dont_write_bytecode = True
import lab
from lab import require


def number(x):
    return type(x) in (float, int) and isfinite(x) and x >= 0


def check_row(data, task, size, row, seen):
    q = row["q"]
    prompt = data["inputs"][f"{task}-{size}-{q}"]
    require(prompt["text"] == lab.prompt(task, q, size, data["template"])
            and number(prompt["prepare_ms"]), "Изменился подготовленный запрос.")
    require(row["run_id"] not in seen and row["status"] == "ok" and row["sends"] == 1
            and row["task_id"] == f"u02-{task}-{size}-{q}", "Повтор или ошибка вызова.")
    seen.add(row["run_id"])
    require(row["n"] == len(prompt["ids"]) == row["prompt_n"] > 0
            and row["reserve"] == lab.DATA["reserve"][task]
            and row["n"] + row["reserve"] <= data["cap"] and row["truncated"] is False,
            "Проверьте длину, резерв, кэш префикса и усечение входа.")
    times = [event[0] for event in row["arrivals"]]
    require(times and all(number(t) for t in times) and times == sorted(times)
            and all(number(row[k]) for k in ("prefill_ms", "decode_ms", "total_ms"))
            and times[-1] <= row["total_ms"] and times[0] == row["ttft_ms"]
            and len(row["arrivals"][0][1]) == 1
            and 0 < row["out"] == sum(len(ids) for _, ids in row["arrivals"]) <= row["reserve"],
            "Не удалось различить токены или восстановить время. Проверьте поток событий.")


def groups(data):
    require(data["feature_trace_id"] == "B" and data["spec_rev"] == "B1"
            and data["template"] in ("plain", "chatml")
            and 1 <= data["cap"] <= data["slot"] == 2048
            and number(data["peak_mib"]) and data["peak_mib"] > 0, "Проверьте условия серии.")
    reps = data["repeats"]
    require(1 <= reps <= 5 and len(data["batches"]) == 12 * reps, "Серия неполна.")
    a, b = lab.DATA["queries"]
    expected = [(0, "ids", "short", [a])]
    expected += [(i, task, size, qs) for i in range(1, reps + 1)
                 for task in ("label", "ids") for size in ("short", "long")
                 for qs in ([a], [b], [a, b])]
    result = defaultdict(list)
    events = data["slot_events"]
    intact = len(events) == 2 * (1 + 16 * reps)
    seen, index = set(), 0
    for batch, (i, task, size, qs) in zip([data["warmup"]] + data["batches"], expected):
        rows = batch["rows"]
        require((batch["repeat"], batch["task"], batch["size"], batch["clients"])
                == (i, task, size, len(qs)) and [r["q"] for r in rows] == qs,
                "Изменились состав или порядок запросов.")
        for row in rows:
            check_row(data, task, size, row, seen)
        segment = events[index:index + 2 * len(qs)]
        index += 2 * len(qs)
        slots = sorted(r["slot"] for r in rows)
        overlap = None
        if intact and all(sorted(s for s, e in segment if e == event) == slots
                          for event in ("start", "end")):
            overlap = (slots == [0, 1] and [e for _, e in segment] == ["start", "start", "end", "end"])
        if i:
            result[task, size, len(qs)].append((rows, overlap))
    return result


def compare(path, data, options):
    cells = groups(data)
    meta = data["meta"]
    kv = 2 * data["n_layer"] * data["n_head_kv"] * (data["n_embd_head_k"] + data["n_embd_head_v"])
    prep = median(item["prepare_ms"] for item in data["inputs"].values())
    print(f"\n{path.name} {meta['ftype']} {data['server']} {data['template']}")
    print(f"Параметров {meta['n_params']}, тензоры {meta['size']} Б, GGUF {data['file_bytes']} Б.")
    print(f"RSS {data['peak_mib']} МиБ, KV {kv} Б/позицию, пул {data['pool_mib']} МиБ.")
    print(f"Подготовка, медиана по восьми запускам {prep:.3f} мс.")
    print("Задача вход клиенты | KV Б | prefill TTFT макс.T (мс) | ток/с | B1 | пары | решение")
    for (task, size, clients), batches in cells.items():
        rows = [r for batch, _ in batches for r in batch]
        budget = max(sum(r["n"] + r["reserve"] for r in batch) for batch, _ in batches)
        prefill = median(r["prefill_ms"] for r in rows)
        ttft = median(r["ttft_ms"] for r in rows)
        total = max(r["total_ms"] for r in rows)
        speeds = []
        for r in rows:
            delta = r["arrivals"][-1][0] - r["ttft_ms"]
            if delta > 0 and r["out"] > 1:
                speeds.append(1000 * (r["out"] - 1) / delta)
        rate = f"{median(speeds):.1f}" if len(speeds) == len(rows) else "н/д"
        correct = sum(lab.valid(task, r["q"], r["answer"]) for r in rows)
        reasons = []
        if correct != len(rows):
            reasons.append("B1")
        if total > options.deadline_ms:
            reasons.append("время")
        if data["peak_mib"] > options.ram_mib:
            reasons.append("RSS")
        pairs = "-"
        if clients == 2:
            overlaps = [pair for _, pair in batches]
            pairs = "?" if None in overlaps else f"{sum(overlaps)}/{len(batches)}"
            if not all(overlaps):
                reasons.append("слоты")
        result = "отказ " + ",".join(reasons) if reasons else "прошёл эту серию"
        print(f"{task:5} {size:5} {clients} | {budget*kv:6} | {prefill:7.3f} {ttft:7.3f} "
              f"{total:7.3f} | {rate:>6} | {correct}/{len(rows)} | {pairs} | {result}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--ram-mib", type=float, default=110)
    parser.add_argument("--deadline-ms", type=float, default=30)
    options = parser.parse_args()
    require(all(number(n) and n > 0 for n in (options.ram_mib, options.deadline_ms)),
            "Укажите положительный бюджет и предельное время.")
    lab.b1()
    print(f"Пределы на серию {options.ram_mib:g} МиБ и на запрос {options.deadline_ms:g} мс.")
    first = None
    seen_runs = set()
    weights = set()
    for path in options.files:
        data = lab.read(path)
        key = ([data[k] for k in ("server", "system", "cpu_threads", "template", "cap", "repeats",
                                   "n_layer", "n_head_kv", "n_embd_head_k", "n_embd_head_v")],
               data["meta"]["n_params"], {k: v["ids"] for k, v in data["inputs"].items()})
        if first is None:
            first = key
        require(first == key, "Условия или токены различаются. Разберите серии отдельно.")
        runs = {r["run_id"] for b in [data["warmup"], *data["batches"]] for r in b["rows"]}
        require(seen_runs.isdisjoint(runs),
                "В файлах повторяется run_id. Проверьте, не открыли ли вы одну серию дважды.")
        seen_runs.update(runs)
        if data["sha256"] in weights:
            print("Повторный замер тех же весов. Для сравнения квантизаций нужен другой GGUF.")
        weights.add(data["sha256"])
        compare(path, data, options)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError, OverflowError) as exc:
        sys.exit(f"Проверьте отчёт. {exc}")
