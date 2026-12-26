"""Заполните три тела функций. Условия и самопроверка в harness/README.md."""


def select(approved, requested):
    """Верните допустимую редакцию или None. Пустое предложение означает автовыбор."""
    raise NotImplementedError


def allow_read(remaining, seen):
    """Разрешено ли тратить попытку на чтение?"""
    raise NotImplementedError


def allow_send(expected, observed):
    """Можно ли использовать этот результат чтения?"""
    raise NotImplementedError
