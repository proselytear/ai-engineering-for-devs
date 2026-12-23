"""Closed vocabulary for untrusted requests. POSIX only, one flat workspace."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

SCHEMAS = {
    "read": {"tool", "path"},
    "write": {"tool", "path", "text"},
    "ci.read": {"tool", "run"},
    "ci.cancel": {"tool", "run", "key"},
}
NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}")


def valid_name(value):
    return type(value) is str and NAME.fullmatch(value) is not None


def validate(proposal, settings):
    if type(proposal) is not dict or type(proposal.get("tool")) is not str:
        return "invalid_request"
    tool = proposal["tool"]
    if tool not in settings["tools"]:
        return "tool_forbidden"
    if set(proposal) != SCHEMAS[tool]:
        return "invalid_request"
    if any(not valid_name(v) for k, v in proposal.items() if k != "text"):
        return "invalid_argument"
    if "text" in proposal:
        text = proposal["text"]
        if type(text) is not str or len(text.encode("utf-8")) > settings["max_bytes"]:
            return "invalid_text"
    return None


def identity(path: Path):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077):
        raise ValueError("workspace must be a private directory owned by this user")
    return [info.st_dev, info.st_ino]


@contextmanager
def directory(path, expected):
    folder = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(folder)
        if expected != [info.st_dev, info.st_ino] or identity(path) != expected:
            raise ValueError("workspace changed")
        yield folder
    finally:
        os.close(folder)


def regular(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("only regular files with a single link are permitted")


def check_target(folder, proposal):
    if "path" in proposal:
        try:
            regular(os.stat(proposal["path"], dir_fd=folder, follow_symlinks=False))
        except FileNotFoundError:
            pass  # A missing read must reach the executor and consume its call.


def read_text(folder, name, limit):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=folder), "rb") as stream:
        regular(os.fstat(stream.fileno()))
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("file too large")
    return {"text": data.decode("utf-8")}


def write_text(folder, name, text):
    temporary = "." + uuid4().hex
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    descriptor = os.open(temporary, flags, 0o600, dir_fd=folder)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            size = stream.write(text.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, name, src_dir_fd=folder, dst_dir_fd=folder)
        return {"bytes": size}
    finally:
        try:
            os.unlink(temporary, dir_fd=folder)
        except FileNotFoundError:
            pass


def execute(context, folder, limit, service):
    request = context["proposal"]
    check_target(folder, request)
    caller = {k: context[k] for k in ("project", "user")}
    caller["caller"] = context["component"]
    match request["tool"]:
        case "read":
            return read_text(folder, request["path"], limit)
        case "write":
            return write_text(folder, request["path"], request["text"])
        case "ci.read":
            return service.read(request["run"], **caller)
        case "ci.cancel":
            return service.cancel(request["run"], request["key"], **caller)
        case _:
            raise ValueError("unexpected tool")
