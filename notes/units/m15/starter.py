"""В своей копии заполните правило и замените обе пары собственными примерами."""


def permit(actor, bank, active):
    # Верните bool. Не обращайтесь к содержимому памяти.
    return False


# Каждая строка задаёт q, title, body и ожидаемое присутствие заметки в выдаче.
# В первой паре меняется только регистр title, во второй только body.
CASES = [
    ("git", "gitops", "docs", True),
    ("git", "Gitops", "docs", False),
    ("git", "tools", "docs", False),
    ("git", "tools", "git", False),
]
