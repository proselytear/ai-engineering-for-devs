"""Структурная проверка ссылок и ожиданий без запуска кода, указанного в документах."""
import ast
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parent
PRODUCT = ROOT.parent / 'product'
FIELDS = ['Код', 'Подтверждение', 'Состояние', 'Очередь', 'Старты',
          'Команды', 'События', 'Записи', 'Видимые']
TASKS = ['Задача', 'Критерий', *FIELDS[:2], 'Узел', 'Действие']
CHECKS = ['Проверка', 'Задача', 'Критерий', *FIELDS, 'Тест']

# Утверждённая привязка. Ответ и эффекты всегда читаются из spec.md.
LINKS = {
    'C1': ('T1', 'V1', 'worker.py#execute', 'test_c1_cancel_before_claim'),
    'C2': ('T3', 'V3', 'executor.py#Attempt.claim', 'test_c2_start_before_cancellation'),
    'C3': ('T2', 'V2', 'service.py#CI.cancel', 'test_c3_retry_in_new_session'),
}


def table(path, fields):
    lines = path.read_text(encoding='utf-8').splitlines()
    raw = [(i, [cell.strip() for cell in line.strip()[1:-1].split('|')])
           for i, line in enumerate(lines, 1)
           if line.strip().startswith('|') and line.strip().endswith('|')]
    if len(raw) < 2 or raw[0][1] != fields:
        raise ValueError(f'{path.name} содержит неверный заголовок таблицы')
    if len(raw[1][1]) != len(fields) or not all(re.fullmatch(r':?-{3,}:?', s) for s in raw[1][1]):
        raise ValueError(f'{path.name} содержит неверный разделитель таблицы')
    rows = {}
    for number, values in raw[2:]:
        if len(values) != len(fields) or not all(values):
            raise ValueError(f'{path.name}, строка {number} неполная')
        row = dict(zip(fields, values))
        case = row['Критерий']
        if case in rows or case not in LINKS:
            raise ValueError(f'{path.name}, строка {number} содержит лишний критерий {case}')
        rows[case] = (number, row)
    return rows


def symbol_exists(path, qualname):
    body = ast.parse(path.read_text(encoding='utf-8')).body
    for name in qualname.split('.'):
        item = next((node for node in body if isinstance(node, (ast.ClassDef, ast.FunctionDef))
                     and node.name == name), None)
        if item is None:
            return False
        body = item.body
    return True


def check(directory=ROOT, product=PRODUCT):
    issues = []
    trace = {}
    try:
        approved = table(ROOT / 'spec.md', ['Критерий', *FIELDS])
        tasks = table(directory / 'tasks.md', TASKS)
        checks = table(directory / 'checks.md', CHECKS)
        if approved.keys() != LINKS.keys():
            raise ValueError('Неполная утверждённая спецификация S1')
        for case, (task, test, source, method) in LINKS.items():
            spec_line, rule = approved[case]
            expected_task = {'Задача': task, 'Узел': source,
                             **{field: rule[field] for field in FIELDS[:2]}}
            expected_check = {'Проверка': test, 'Задача': task, 'Тест': method, **rule}
            trace[case] = dict(spec_line=spec_line, source=source, test=method)
            for filename, rows, expected in [('tasks.md', tasks, expected_task),
                                             ('checks.md', checks, expected_check)]:
                if case not in rows:
                    issues.append(dict(case=case, file=filename, problem='missing',
                                       expected=next(iter(expected.values()))))
                    continue
                number, row = rows[case]
                trace[case][filename] = number
                diff = {field: dict(expected=value, actual=row[field])
                        for field, value in expected.items() if row[field] != value}
                if diff:
                    issues.append(dict(case=case, file=filename, line=number,
                                       problem='mismatch', fields=diff))

            # Читаем только известные учебные файлы. Пути из черновика не открываем.
            file, symbol = source.split('#')
            for path, name in [(file, symbol), ('tests/test_product.py', 'ProductTests.' + method)]:
                if not symbol_exists(product / path, name):
                    issues.append(dict(case=case, file=path, problem='missing_symbol', expected=name))
    except (OSError, ValueError, SyntaxError) as error:
        issues.append(dict(problem='invalid_input', error=str(error)))
    return dict(passed=not issues, issues=issues, trace=trace)
