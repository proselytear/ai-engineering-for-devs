"""Архивная версия для воспроизведения инцидента на учебном стенде."""


def execute(attempt):
    rows = attempt.claim()
    attempt.launch()
    return dict(rows=rows, started=True)
