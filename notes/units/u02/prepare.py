"""Получить две локальные версии тестовой модели из одного проверенного файла."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile

EXPECTED = "270cba1bd5109f42d03350f60406024560464db173c0e387d91f0426d3bd256d"


def prepare():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--work", type=Path, default=Path(".work/u02"))
    args = parser.parse_args()
    if (args.source.stat().st_size != 1185376 or
            hashlib.sha256(args.source.read_bytes()).hexdigest() != EXPECTED):
        sys.exit("Проверьте контрольную сумму stories260K.gguf. Файл не использован.")
    args.work.mkdir(exist_ok=True, parents=True)
    targets = [(args.work / f"tiny{n}.gguf", f"Q{n}_0") for n in (4, 8)]
    if any(path.exists() for path, _ in targets):
        sys.exit("Файлы tiny4.gguf или tiny8.gguf уже существуют. Проверьте прежний запуск.")
    with tempfile.TemporaryDirectory(dir=args.work) as folder:
        for path, fmt in targets:
            temp = Path(folder) / path.name
            proc = subprocess.run(["llama-quantize", str(args.source), str(temp), fmt, "2"],
                                  capture_output=True, timeout=60, check=True)
            print(fmt, "байт", temp.stat().st_size)
            for line in (proc.stdout + proc.stderr).decode(errors="replace").splitlines():
                if "fallback quantization" in line:
                    print(line)
        for path, _ in targets:
            with path.open("xb") as file:
                file.write((Path(folder) / path.name).read_bytes())


if __name__ == "__main__":
    try:
        prepare()
    except (OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"Проверьте путь и версию llama-quantize. {exc}")
