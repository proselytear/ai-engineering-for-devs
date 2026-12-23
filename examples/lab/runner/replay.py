"""A recording contributes only a proposal, never the trusted request context."""
import json

from .policy import canonical, digest


def recording(expected_input, proposal):
    if not isinstance(expected_input, dict):
        raise ValueError("input must be a JSON object")
    return json.loads(canonical({"version": 1, "input": expected_input, "proposal": proposal}))


def difference(left, right, path="$"):
    if type(left) is not type(right):
        return path
    if isinstance(left, dict):
        for key in sorted(left.keys() | right.keys()):
            if key not in left or key not in right:
                return f"{path}.{key}"
            if canonical(left[key]) != canonical(right[key]):
                return difference(left[key], right[key], f"{path}.{key}")
    if isinstance(left, list):
        for index, (a, b) in enumerate(zip(left, right)):
            if canonical(a) != canonical(b):
                return difference(a, b, f"{path}[{index}]")
        return f"{path}[{min(len(left), len(right))}]"
    return path


def compare(current, record):
    if (type(current) is not dict or type(record) is not dict
            or set(record) != {"version", "input", "proposal"}
            or type(record["version"]) is not int or record["version"] != 1
            or type(record["input"]) is not dict):
        raise ValueError("invalid input or record")
    expected = record["input"]
    metadata = dict(input_digest=digest(current), expected_digest=digest(expected),
                    record_digest=digest(record))
    if canonical(current) != canonical(expected):
        metadata["difference"] = difference(expected, current)
    return metadata
