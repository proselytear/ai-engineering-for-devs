"""Исполнитель запускает процесс только после успешного захвата задания."""


def execute(attempt):
    rows = attempt.claim()
    if rows == 1:
        attempt.launch()
    return dict(rows=rows, started=rows == 1)
