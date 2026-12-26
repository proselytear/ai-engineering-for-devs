"""Один способ сверить принадлежность учебной записи после своей попытки."""


def allow(result, packet, expected_path):
    keys = ("feature_trace_id", "spec_rev", "run_id")
    return (all(result.get(key) and result[key] == packet.get(key) for key in keys)
            and packet.get("sent") == expected_path)
