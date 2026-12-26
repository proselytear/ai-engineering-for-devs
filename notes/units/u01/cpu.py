"""Ограниченный по времени опыт. Сеть нужна только при явном --download."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import urllib.request
from uuid import uuid4

sys.dont_write_bytecode = True
from lab import WORK, label, show, softmax

MODEL = "shibatch/tiny1m"
REV = "fdacad8ff9dc27bd72c77d3684075a494be1ba11"
FILES = {
    "config.json": "f32bc3b584e2712e285432a1d0532cd2c71addfe68859b5bec053d25de6ebb7a",
    "tokenizer.model": "dfff07d929db979913f166ec94a6f5ecad4c70cfed8eb5c9cbe7e464455e46f5",
    "model.safetensors": "f30ae85c53797b5944da7f235162756b31987233b44eac36ed449afd1b82523b",
}
ROOT = WORK / "tiny1m" / REV
TEMPLATE = ("B1. Include the note if title contains q. Match case. "
            "title=Java, q={q}. Reply {yes} for include or {no} for exclude. Answer:")
TOL = 0.0005


def prepare(download):
    for name, digest in FILES.items():
        path = ROOT / name
        if not path.exists():
            if not download:
                raise ValueError(f"Нет {name}. Сначала выполните --download.")
            ROOT.mkdir(parents=True, exist_ok=True)
            url = f"https://huggingface.co/{MODEL}/resolve/{REV}/hf/{name}"
            print(f"Загрузка {name}", flush=True)
            with urllib.request.urlopen(url, timeout=60) as response:
                payload = response.read(4_000_001)
            if hashlib.sha256(payload).hexdigest() != digest:
                raise ValueError(f"Не совпала SHA-256 для {name}. Файл не сохранён.")
            with path.open("xb") as fp:
                fp.write(payload)
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Повреждён {path}. Переместите этот файл и повторите --download.")
    print(f"{MODEL} {REV}. Проверены три файла.", flush=True)


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--download", action="store_true", help="получить три открытых файла")
    modes.add_argument("--run", action="store_true", help="локальный проход на CPU")
    parser.add_argument("--labels", nargs=2, default=["Y", "N"], metavar=("YES", "NO"))
    parser.add_argument("--point", type=float, default=0.90)
    parser.add_argument("--top-p", type=float, default=0.4)
    if os.environ.get("U01_WORKER") == "1":
        return parser.parse_args()
    args = parser.parse_args()
    env = dict(os.environ, U01_WORKER="1", HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
               HF_HOME=str(WORK / "hf"), TORCH_HOME=str(WORK / "torch"))
    limit = 360 if args.download else 120
    try:
        job = subprocess.run([sys.executable, "-B", __file__, *sys.argv[1:]], env=env, timeout=limit)
    except subprocess.TimeoutExpired:
        sys.exit(f"Лимит {limit} с. Проверьте сеть для загрузки или среду CPU для запуска.")
    sys.exit(job.returncode)


def experiment(args):
    import torch
    import sentencepiece as spm
    import transformers
    from transformers import LlamaForCausalLM

    labels = args.labels
    if len(set(labels)) != 2 or not all(s.isascii() and s.isalpha() and len(s) <= 16 for s in labels):
        raise ValueError("Нужны две разные латинские метки.")
    if not (0 < args.top_p <= 1 and 0 <= args.point < 1):
        raise ValueError("Нужно 0 < top-p ≤ 1 и 0 ≤ point < 1.")
    torch.set_num_threads(2)
    sp = spm.SentencePieceProcessor(model_file=str(ROOT / "tokenizer.model"))
    model, loading = LlamaForCausalLM.from_pretrained(
        ROOT, local_files_only=True, use_safetensors=True, dtype=torch.float32,
        attn_implementation="eager", output_loading_info=True,
    )
    if any(loading.get(k) for k in ("missing_keys", "unexpected_keys", "mismatched_keys", "error_msgs")):
        raise ValueError("Веса не соответствуют архитектуре.")
    model.eval().to("cpu")
    layers = model.model.layers
    mlps = sorted({type(block.mlp).__name__ for block in layers})
    if mlps != ["LlamaMLP"] or model.lm_head.bias is not None:
        raise ValueError("Проверьте устройство блока и выходной проекции.")
    meta = dict(model=MODEL, revision=REV, files=FILES, python=sys.version.split()[0],
                torch=torch.__version__, transformers=transformers.__version__,
                sentencepiece=spm.__version__, layers=len(layers), mlp=mlps,
                width=model.config.hidden_size, vocab=sp.vocab_size(), template=TEMPLATE,
                device="cpu", dtype="float32", threads=torch.get_num_threads(),
                top_p=args.top_p, point=args.point, temperature=1, tolerance=TOL,
                feature_trace_id="B", spec_rev="B1", task_id="u01-compare",
                run_id=uuid4().hex, trace_id=uuid4().hex, cases=[])
    print(f"CPU, FP32, слоёв {len(layers)}, FFN {mlps}, ширина {meta['width']}.")
    with torch.inference_mode():
        for q in ("av", "Av"):
            prompt = TEMPLATE.format(q=q, yes=labels[0], no=labels[1])
            prefix = sp.encode(prompt, add_bos=True)
            tokens = {}
            for name in labels:
                complete = sp.encode(prompt + name, add_bos=True)
                if complete[:-1] != prefix or sp.decode(complete) != prompt + name:
                    raise ValueError(f"{name} не добавляет ровно один токен к этому входу. Смените метки.")
                tokens[name] = complete[-1]
            if len(set(tokens.values())) != 2 or len(prefix) + 1 > model.config.max_position_embeddings:
                raise ValueError("Нужны разные номера и свободная позиция для ответа.")

            def forward(ids):
                return model(torch.tensor([ids]), output_hidden_states=True, use_cache=False)

            # Позиция прогноза остаётся одной и той же во всех трёх проходах.
            i = len(prefix) - 1
            base = forward(prefix)
            first = base.hidden_states[0][0, i]
            if not torch.equal(first, model.get_input_embeddings().weight[prefix[i]]):
                raise ValueError("Входная строка не совпала с эмбеддингом.")
            h = base.hidden_states[-1][0, i]
            logits = base.logits[0, i].double()
            if not torch.isfinite(logits).all():
                raise ValueError("Неконечные логиты.")
            print(f"\n{prompt}\nДлина {len(prefix)}, позиция {i} с нуля, номера {prefix}")
            print(f"Метки {tokens}. Начало входного вектора {first[:3].tolist()}.")
            reconstructed, delta = {}, {}
            for name, token in tokens.items():
                row = model.get_output_embeddings().weight[token]
                projected = torch.dot(h.double(), row.double()).item()
                reconstructed[name] = projected
                extended = forward(prefix + [token])
                drift = (extended.logits[0, i].double() - logits).abs().max().item()
                delta[name] = drift
                print(f"{name}  скалярное произведение {projected:.7f}  "
                      f"логит {logits[token]:.7f}  сдвиг строки до метки {drift:.3g}")
                if not (drift <= TOL and abs(projected - logits[token].item()) <= TOL):
                    raise ValueError("Превышен допуск. Проверьте позицию прогноза и точность вычислений.")

            target = label("Java", q, labels)
            full = softmax(dict(enumerate(logits.tolist())))
            loss = -math.log(full[tokens[target]])
            reference = -logits.log_softmax(dim=0)[tokens[target]].item()
            if not math.isclose(loss, reference, abs_tol=1e-8):
                raise ValueError("Проверьте знаменатель softmax.")
            rows = show(full, list(tokens.values()), args.top_p, args.point)
            for row in rows:
                row["piece"] = sp.id_to_piece(row["selected"])
                row["correct"] = row["selected"] == tokens[target]
            print(f"B1={target}, потеря одной позиции {loss:.6f}. "
                  f"Выбор в паре после top-p: {rows[-1]['piece']}.")
            meta["cases"].append(dict(q=q, prompt=prompt, ids=prefix, length=len(prefix),
                                      position=i, labels=tokens, target=target, loss=loss,
                                      original_logits=logits.tolist(), projected=reconstructed,
                                      max_delta=delta, modes=rows))
    path = WORK / f"cpu-{meta['run_id']}.json"
    with path.open("x", encoding="utf-8") as file:
        json.dump(meta, file, ensure_ascii=False, indent=2, allow_nan=False)
    print(f"Профиль {path}")


if __name__ == "__main__":
    args = arguments()
    try:
        prepare(args.download)
        if args.run:
            experiment(args)
    except Exception as exc:
        sys.exit(f"Опыт У01 остановлен. {exc}")
