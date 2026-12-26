"""Стартовое правило. Исправьте его и запустите lab.py --guard."""


def allow(packet, approved):
    # В packet есть answer. Любое поле из source, spec_rev и sha256 может отсутствовать.
    # approved: spec_rev, source, sha256 из решения для текущего изменения.
    return bool(packet.get("answer"))
