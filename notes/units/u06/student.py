"""Правила общего шлюза. Для проверки используйте lab.py --student."""


def select(allowed, ready):
    """Имена в allowed упорядочены по предпочтению. ready содержит доступные имена."""
    raise NotImplementedError("Допишите select в units/u06/student.py")


def fits(length, reserve, cap):
    """Число входных токенов, запас на вывод и доступное окно."""
    raise NotImplementedError("Допишите fits в units/u06/student.py")


def admit(team, used, quota):
    """used хранит число начатых попыток по командам, quota общая по величине."""
    raise NotImplementedError("Допишите admit в units/u06/student.py")


def partition(team, revision, model, prompt_hash):
    """Верните неизменяемый ключ записи."""
    raise NotImplementedError("Допишите partition в units/u06/student.py")


def may_show(team, owner, readable):
    """readable отражает текущее право на источник в выбранной команде."""
    raise NotImplementedError("Допишите may_show в units/u06/student.py")
