"""Состав локального комплекта. Контрольные суммы выявляют изменения файлов."""
import hashlib
import json
import platform
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
PATTERNS = ("product/*.py", "product/*.sql", "runner/*.py", "runner/*.json", "runner/rules/*.rego")


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def digest(value):
    return sha(encode(value).encode())


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def sources(root):
    return {p.relative_to(root).as_posix(): sha(p.read_bytes()) for pattern in PATTERNS
            for p in sorted(root.glob(pattern)) if p.is_file() and not p.name.startswith("test_")}


def inventory(version_map, binaries):
    return {name: binaries[version] for name, version in version_map.items()}


def build_manifest(files, variant):
    evaluator = {p.name: sha(p.read_bytes()) for ext in ("*.py", "*.json") for p in HERE.glob(ext)
                 if not p.name.startswith("test_")}
    product = {k: v for k, v in files.items() if k.startswith("product/")}
    runner = {k: v for k, v in files.items() if k.startswith("runner/")}
    binaries = {"good": product["product/worker.py"], "old": product["product/worker_old.py"]}
    service = digest({"sources": product, "variant": "duplicate" if variant == "duplicate" else "good"})
    workers = {"worker-1": binaries["old" if variant == "old" else "good"], "worker-2": binaries["good"]}
    return {"environment": "TEST", "variant": variant, "files": files, "revision": digest(product),
            "service": service, "binaries": binaries, "workers": workers,
            "harness": digest(runner), "evaluator": digest(evaluator), "scenarios": evaluator,
            "runtime": {"python": platform.python_version(), "system": platform.system(),
                        "machine": platform.machine()}}


def stage(directory, variant):
    files = sources(LAB)
    bundle = directory / "bundle"
    for name in files:
        dest = bundle / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes((LAB / name).read_bytes())
    return build_manifest(files, variant)


def probe(bundle, work, action, **kwargs):
    invocation = [sys.executable, "-I", "-B", str(HERE / "probe.py"), str(bundle.resolve()),
                  str(work.resolve()), action, encode(kwargs)]
    child = subprocess.run(invocation, cwd=bundle, text=True, encoding="utf-8",
                           capture_output=True, timeout=45)
    if child.returncode:
        raise RuntimeError(f"{action} завершился с кодом {child.returncode}: {child.stderr[-1500:]}")
    return json.loads(child.stdout)
