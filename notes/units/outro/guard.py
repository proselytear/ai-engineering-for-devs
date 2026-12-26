"""Стартовый вариант. Сначала запустите как есть, затем измените свою копию."""


def allow(result, packet, expected_path):
    # result приходит из Hooks.review. packet содержит feature_trace_id,
    # spec_rev, run_id и sent. В учебной записи задан точный порядок параметров.
    # Можно ли относить этот отчёт к нашему поручению и запросу?
    return bool(packet.get("sent"))
