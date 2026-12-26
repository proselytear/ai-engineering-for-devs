"""Send just one local teaching prompt to Ollama. No credentials or proxy."""
import argparse
import http.client
import json
from pathlib import Path
import sys


def ask(prompt, model, timeout=180):
    if not prompt.strip() or len(prompt.encode()) > 65536:
        raise ValueError("Нужен непустой учебный текст до 64 КиБ.")
    body = json.dumps(dict(model=model, prompt=prompt, stream=False, think=False,
                           options=dict(temperature=0, num_predict=768))).encode()
    client = http.client.HTTPConnection("127.0.0.1", 11434, timeout=timeout)
    try:
        client.request("POST", "/api/generate", body, {"Content-Type": "application/json"})
        response = client.getresponse()
        if response.status != 200:
            raise ValueError(f"Ollama вернул HTTP {response.status}. Проверьте ollama list.")
        data = json.loads(response.read(2_000_000))
        if not data.get("response", "").strip():
            raise ValueError("Пустой ответ. Проверьте поддержку модели в Ollama.")
        return data
    finally:
        client.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("prompt", type=Path)
    cli.add_argument("--model", default="qwen3.5:4b")
    args = cli.parse_args()
    try:
        if not args.prompt.is_file() or args.prompt.stat().st_size > 65536:
            cli.error("Укажите текстовый файл до 64 КиБ.")
        result = ask(args.prompt.read_text(encoding="utf-8"), args.model)
        print(result["response"])
        for key in ("model", "prompt_eval_count", "eval_count", "total_duration", "done_reason"):
            print(f"{key} = {result.get(key, '?')}", file=sys.stderr)
    except (OSError, ValueError, http.client.HTTPException) as exc:
        cli.exit(1, f"{exc}\nПроверьте локальный сервер на 127.0.0.1:11434 или продолжите по записи.\n")
