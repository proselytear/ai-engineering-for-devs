"""Заполните три тела функций. Условия и самопроверка в harness/README.md."""


def select(approved, requested):
    """Верните допустимую редакцию или None. Для автовыбора requested должен быть None. Пустую строку отклоните."""
    raise NotImplementedError


def allow_read(remaining, seen):
    """Разрешено ли тратить попытку на чтение?"""
    raise NotImplementedError


def allow_send(expected, observed):
    """Можно ли использовать этот результат чтения?"""
    raise NotImplementedError
