"""Локальный CPU-профиль. Вызывать через lab.py --cpu с ограничением времени."""
import hashlib
import math
import os
import random
import sys
import time

from lab import (HERE, NOTES, WORK, PLAIN, PROFILES, attempt, audit, decide,
                 pack, prompt, read, score, summary)

ROOT = WORK / "cpu"
os.environ.update(HF_HOME=str(ROOT / "cache"), HF_HUB_OFFLINE="1",
                  TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                  TOKENIZERS_PARALLELISM="false", OMP_NUM_THREADS="1")
try:
    import torch
    from transformers import LlamaConfig, LlamaForCausalLM
    from peft import LoraConfig, PeftModel, get_peft_model
except ImportError as exc:
    sys.exit("Проверьте окружение и requirements.txt. " + str(exc))

from importlib.metadata import version

SEED, EOS, MAX_INPUT, MAX_NEW = 91, 2, 448, 48
STEPS = (8, 24, 48)
# Короткий фиксированный словарь, не обучаем его по выборке.
PIECES = [b"", b"", b""] + [bytes([i]) for i in range(256)]
PIECES += [b'{"suggestion":"', b'{"suggestion":null}', b'"}']
torch.set_num_threads(1)
torch.manual_seed(SEED)


def peak():
    if sys.platform == "win32":
        import psutil
        size = psutil.Process().memory_info().peak_wset
    else:
        import resource
        size = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if sys.platform != "darwin":
            size *= 1024
    return round(size / (1024 ** 2), 2)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(name, data):
    with (ROOT / name).open("x", encoding="utf-8") as f:
        f.write(pack(data) + "\n")


def identity():
    files = [WORK / "train.json", WORK / "prompt.txt", HERE / "validation.json",
             HERE / "heldout.json", HERE / "lab.py", HERE / "cpu.py",
             NOTES / "harness" / "specs" / "B1.md"]
    return dict(files={p.name: sha(p) for p in files},
                versions={p: version(p) for p in ("torch", "peft", "transformers")},
                seed=SEED, device="cpu", dtype="float32", encoding="bytes+3-json-pieces-v1")


def model_files():
    return {str(p.relative_to(ROOT)): sha(p) for p in ROOT.glob("*/**/*")
            if p.is_file() and p.relative_to(ROOT).parts[0] in ("base", "adapter")
            and p.suffix in (".safetensors", ".json")}


def tiny():
    cfg = LlamaConfig(vocab_size=len(PIECES), hidden_size=64, intermediate_size=128,
                      num_hidden_layers=2, num_attention_heads=4, num_key_value_heads=4,
                      max_position_embeddings=512, pad_token_id=0, bos_token_id=1,
                      eos_token_id=EOS, use_cache=False)
    return LlamaForCausalLM(cfg).cpu().float()


def attach(base):
    cfg = LoraConfig(r=4, lora_alpha=8, target_modules=["q_proj", "v_proj"],
                     lora_dropout=0.0, bias="none", task_type="CAUSAL_LM")
    model = get_peft_model(base, cfg)
    names = [name for name, p in model.named_parameters() if p.requires_grad]
    if not names or any("lora_" not in name for name in names):
        raise ValueError("Разморожены неверные параметры")
    return model


def tokens(text):
    data = text.encode("utf-8")
    ids = []
    pos = 0
    while pos < len(data):
        token = next((i for i in range(259, len(PIECES)) if data.startswith(PIECES[i], pos)),
                     data[pos] + 3)
        ids.append(token)
        pos += len(PIECES[token])
    return ids


def prefix(text):
    ids = [1] + tokens(text + "\n")
    if len(ids) > MAX_INPUT:
        raise ValueError("Вход длиннее 448 токенов. Сократите текст до начала опыта")
    return ids


def pair(text, target):
    left = prefix(text)
    right = tokens(pack({"suggestion": target})) + [EOS]
    if len(right) > MAX_NEW:
        raise ValueError("Слишком длинная цель SFT")
    return torch.tensor([left + right]), torch.tensor([[-100] * len(left) + right])


def loss(model, item):
    x, y = item
    value = model(input_ids=x, labels=y, use_cache=False).loss
    if not math.isfinite(value.item()):
        raise ValueError("Неконечные потери")
    return value


def update(model, opt, item):
    model.train()
    opt.zero_grad(set_to_none=True)
    value = loss(model, item)
    value.backward()
    opt.step()
    return value.item()


@torch.no_grad()
def average(model, pairs):
    model.eval()
    return sum(loss(model, item).item() for item in pairs) / len(pairs)


def primer():
    # Другие заголовки и просьбы. Здесь учим основу форме ответа.
    model = tiny()
    opt = torch.optim.AdamW(model.parameters(), lr=0.003)
    rng = random.Random(SEED)
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    for i in range(640):
        # Одинаковая форма задачи при разных длинах. Синтетические слова
        # с разными прописными инициалами, остальные буквы строчные.
        initials = rng.sample(alphabet, rng.randint(2, 4))
        titles = [c + "".join(rng.choices(alphabet.lower(), k=rng.randint(2, 9)))
                  for c in initials]
        missing = i % 3 == 0
        row = dict(titles=titles, request="none of these" if missing else "first title")
        update(model, opt, pair(prompt(row, PLAIN), None if missing else initials[0]))
    model.save_pretrained(ROOT / "base", safe_serialization=True)
    return model


@torch.no_grad()
def generate(model, text):
    model.eval()
    left = prefix(text)
    output = model.generate(input_ids=torch.tensor([left]), max_new_tokens=MAX_NEW,
                            do_sample=False, use_cache=False, pad_token_id=0, eos_token_id=EOS)
    ids = output[0, len(left):].tolist()
    if not ids or ids[-1] != EOS or any(i < 3 for i in ids[:-1]):
        return "<incomplete>"
    try:
        return b"".join(PIECES[i] for i in ids[:-1]).decode("utf-8")
    except UnicodeDecodeError:
        return "<invalid-utf8>"


def measure(model, rows, instruction, phase):
    results = []
    for i, row in enumerate(rows):
        text = prompt(row, instruction)
        started = time.perf_counter()
        result = attempt(row, f"u03-{phase}-{i}", instruction, lambda s: generate(model, s))
        result.update(seconds=time.perf_counter() - started,
                      input_sha256=hashlib.sha256(bytes(text, "utf-8")).hexdigest(),
                      family=row["family"])
        results.append(result)
    return results


def probe(train):
    model = attach(tiny())
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=0.003)
    before = [p.detach().clone() for p in model.parameters() if p.requires_grad]
    item = max(train, key=lambda a: a[0].numel())
    started = time.perf_counter()
    first = update(model, opt, item)
    params = [p for p in model.parameters() if p.requires_grad]
    changed = sum(not torch.equal(p, q) for p, q in zip(before, params))
    if not changed:
        raise ValueError("Шаг не изменил адаптер")
    report = dict(seconds=time.perf_counter() - started, peak_MiB=peak(), loss=first,
                  targets=int((item[1] != -100).sum()), sequence=item[0].numel(),
                  trainable=sum(p.numel() for p in params), tensors_changed=changed)
    write("probe.json", dict(report=report, identity=identity()))
    print("Один пробный шаг без сохранения весов", pack(report))


def fit(train, validation, improved, budget):
    if read(ROOT / "probe.json")["identity"] != identity():
        raise ValueError("Изменились условия после пробы")
    if (ROOT / "base").exists():
        raise ValueError("Сохраните прежний опыт и начните в новой папке cpu")
    if not math.isfinite(budget) or budget <= 0:
        raise ValueError("Укажите положительный бюджет в секундах")
    started = time.perf_counter()
    base = primer()
    # В учебном снимке запись есть. Меняем только доступность её заголовка.
    full = read(HERE / "replay.json")[1]
    short = dict(full, titles=[full["titles"][0], full["titles"][2]])
    views = {}
    for key, view, ins in (("omitted", short, PLAIN), ("full", full, PLAIN),
                           ("rephrased", full, improved)):
        def predict(text):
            return generate(base, text)
        # Оценка всегда по полному снимку. Для неполного входа скрываем
        # заголовок перед отправкой, а не только в журнале.
        views[key] = attempt(full, "u03-source", ins, predict, visible=view)
        views[key]["visible"] = view["titles"]
    write("context.json", views)
    # Обе инструкции проверяются до обучения поправки.
    for name, instruction in (("base", PLAIN), ("prompt", improved)):
        responses = measure(base, validation, instruction, "val")
        write(name + "-val.json", responses)
        print(name, pack(summary(responses)))
    model = attach(base)
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=0.003)
    reference = [pair(prompt(row, PLAIN), row["target"]) for row in validation]
    history, best = [], None
    order = list(range(len(train)))
    rng = random.Random(SEED)
    adapter_time = 0.0
    for step in range(1, max(STEPS) + 1):
        if (step - 1) % len(train) == 0:
            rng.shuffle(order)
        begin = time.perf_counter()
        update(model, opt, train[order[(step - 1) % len(train)]])
        adapter_time += time.perf_counter() - begin
        if step not in STEPS:
            continue
        responses = measure(model, validation, PLAIN, "val")
        val = average(model, reference)
        counts = summary(responses)
        row = dict(step=step, train_loss=average(model, train), val_loss=val, **counts)
        history.append(row)
        print(pack(row))
        write(f"step-{step}.json", responses)
        # Сначала ответы, затем среднее потерь с одинаковым весом примеров.
        key = (counts["accepted"], -counts["unsafe"], -val)
        if best is None or key > best:
            best, chosen = key, step
            model.save_pretrained(ROOT / "adapter", safe_serialization=True, save_embedding_layers=False)
    report = dict(identity=identity(), files=model_files(), steps=history, selected=chosen,
                  instruction=improved, budget_seconds=budget, peak_MiB=peak(),
                  update_seconds=adapter_time, preparation_seconds=time.perf_counter() - started)
    write("registry.json", report)
    print("Выбрана точка", chosen, "Пик процесса, МиБ", report["peak_MiB"],
          "Обновления LoRA, с", round(adapter_time, 3))


def load(profile, registry):
    if registry["identity"] != identity() or registry["files"] != model_files():
        raise ValueError("Не совпали версии данных, кода или весов")
    base = LlamaForCausalLM.from_pretrained(ROOT / "base", local_files_only=True,
                                           use_safetensors=True).cpu().float()
    if profile == "lora":
        base = PeftModel.from_pretrained(base, str(ROOT / "adapter"), local_files_only=True)
    return base.eval()


def compare(reg, cases):
    results = {}
    if (ROOT / "opened.json").exists():
        raise ValueError("Оценка уже открыта. Проверьте comparison.json и записи запуска")
    if reg["identity"] != identity() or reg["files"] != model_files():
        raise ValueError("Не совпали версии данных, кода или весов")
    write("opened.json", {"identity": reg["identity"], "selected": reg["selected"]})
    for name in PROFILES:
        model = load(name, reg)
        ins = reg["instruction"] if name == "prompt" else PLAIN
        results[name] = measure(model, cases, ins, "final")
        write(name + "-final.json", results[name])
    for a, b in zip(results["base"], results["lora"], strict=True):
        if a["input_sha256"] != b["input_sha256"]:
            raise ValueError("Разные входы при проверке адаптера")
    counts = {name: summary(values) for name, values in results.items()}
    cost = reg["preparation_seconds"] + sum(x["seconds"] for x in results["lora"])
    result = decide(counts, cost, reg["budget_seconds"])
    report = dict(counts=counts, recommendation=result, trial_seconds=cost,
                  per_accepted=cost / counts["lora"]["accepted"] if counts["lora"]["accepted"] else None,
                  selected=reg["selected"], peak_MiB=peak())
    write("comparison.json", report)
    print(pack(report))


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    cmd = sys.argv[1]
    train = read(WORK / "train.json")
    validation = read(HERE / "validation.json")
    improved = (WORK / "prompt.txt").read_text(encoding="utf-8").strip()
    if not improved or improved == PLAIN:
        raise ValueError("Нужна отдельная инструкция для варианта prompt")
    audit(("train", train), ("validation", validation), ("demo", read(HERE / "replay.json")))
    for row in validation:
        if not score(row, pack({"suggestion": row["target"]}))["accepted"]:
            raise ValueError("Ошибка разметки валидации")
    pairs = [pair(prompt(row, PLAIN), row["target"]) for row in train]
    if cmd == "probe":
        probe(pairs)
    elif cmd == "fit":
        fit(pairs, validation, improved, float(sys.argv[2]))
    else:
        reg = read(ROOT / "registry.json")
        if cmd == "compare":
            cases = read(HERE / "heldout.json")
            audit(("train", train), ("validation", validation), ("final", cases),
                  ("demo", read(HERE / "replay.json")))
            compare(reg, cases)
        else:
            profile = sys.argv[2]
            model = load(profile, reg)
            row = read(HERE / "replay.json")[int(sys.argv[3]) - 1]
            ins = reg["instruction"] if profile == "prompt" else PLAIN
            result = measure(model, [row], ins, "diagnostic")[0]
            print(pack(dict(profile=profile, **result)))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        sys.exit("CPU-проверка прервана. " + str(exc))
