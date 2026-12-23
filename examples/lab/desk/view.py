"""Escaped HTML only. The client script switches pre-rendered panels locally."""
from base64 import b64encode
from hashlib import sha256
from html import escape
import json
from pathlib import Path
from string import Template

from verification.manifest import digest, read

HERE = Path(__file__).parent
FILES = (
    ("runner/policy.py", "Кто вправе отменить сборку", "def local_allow(", "def opa_allow(",
     'context["component"] == "client"'),
    ("product/executor.py", "Как исполнитель занимает место", "    def claim(", "    def launch(",
     "UPDATE runs SET state="),
    ("product/service.py", "Почему служба вернула 409", "            saved = db.execute(",
     "            confirmation_id, event_id =", 'return reject(409, \'not_queued\')'),
    ("product/worker.py", "Когда запускается процесс", "def execute(", None, "attempt.launch()"),
)
STEPS = (
    ("Чтение очереди", "Агент", "queued", "teal", "Сборка ещё ждёт",
     "Воспроизведено предложение прочитать run-42. Локальная служба вернула состояние очереди. "
     "Этот ответ описывает момент чтения.", 0),
    ("Попытка отмены", "Агент", "Отказ", "amber", "Шлюз остановил запрос",
     "У агента есть подтверждение для run-42, но правило разрешает отмену только клиенту инженера. "
     "Счётчик обращений и остаток бюджета не изменились.", 0),
    ("Старт сборки", "Исполнитель", "running", "blue", "Исполнитель успел первым",
     "Условное обновление затронуло одну строку. Исполнитель запустил локальный процесс. "
     "Этот шаг выполняется в CI независимо от шлюза агента.", 1),
    ("Запрос инженера", "Клиент", "409", "amber", "CI отклонила отмену",
     "Шлюз пропустил подтверждённый запрос клиента. Служба обновляет только ожидающие сборки. "
     "Для run-42 уже записан старт, поэтому CI вернула not_queued.", 2),
    ("Повторное чтение", "Агент", "running", "blue", "Сборка продолжает работу",
     "Новое чтение подтверждает состояние running. Сверьте его с журналом CI. "
     "Убедитесь, что команд прерывания и событий отмены нет.", 3),
)
CASES = {"C1": "Отмена до старта", "C1-worker-2": "Отмена на втором исполнителе",
         "C2": "Старт до отмены", "C3": "Повтор при потере ответа",
         "delivery": "Повторная доставка уведомления"}
GATEWAY = {"budget": "Смена лимитов", "policy": "Отказ политики и восстановление",
           "restart": "Общий бюджет после перезапуска", "replay": "Изменение входа записи"}


def safe(value):
    return escape(str(value))


def raw(label, value):
    body = escape(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))
    return f'<details><summary>{safe(label)}</summary><pre>{body}</pre></details>'


def group(name, label, content, *, default=0, menu=False):
    tabs, panels = [], []
    for index, (title, body) in enumerate(content):
        key = f"{name}-{index}"
        active = index == default
        tabs.append(f'<button type="button" role="tab" id="t-{key}" aria-controls="{key}"'
                    f' aria-selected="{str(active).lower()}" tabindex="{0 if active else -1}">{title}</button>')
        panels.append(f'<section role="tabpanel" id="{key}" aria-labelledby="t-{key}"'
                      f' tabindex="0" class="{"shown" if active else "off"}">{body}</section>')
    orientation = "vertical" if menu else "horizontal"
    return (f'<div class="{"split" if menu else "primary"}"><div role="tablist" '
            f'aria-orientation="{orientation}" aria-label="{safe(label)}">{"".join(tabs)}</div>'
            f'<div class="panels">{"".join(panels)}</div></div>')


def metrics(items):
    return '<dl class="stats">' + "".join(
        f'<div><dt>{safe(key)}</dt><dd>{safe(value)}</dd></div>' for key, value in items) + "</dl>"


def steps(evidence):
    content = []
    effects = {e["operation"]: e for e in evidence["executor"]}
    for index, (info, step) in enumerate(zip(STEPS, evidence["steps"], strict=True)):
        name, actor, badge, tint, title, explanation, source = info
        entry = step["outcome"]
        label = (f'<span class="number">0{index + 1}</span><span class="item"><b>{name}</b>'
                 f'<small>{actor}</small></span><span class="pill {tint}">{badge}</span>')
        operation = entry.get("operation")
        actual = effects.get(operation)
        detail = raw("Запуск исполнителя" if not operation else "Запрос и решение шлюза", entry)
        if operation:
            detail += raw("Запись исполнителя" if actual else "Совпадений у исполнителя нет", actual)
        detail += raw(f'События CI за шаг ({len(step["events"])})', step["events"])
        if index == 4:
            detail += raw("Снимок CI после прогона", evidence["final"])
        numbers = metrics([("Состояние", step["state"]), ("Вызовов через шлюз", step["calls"]),
                           ("Осталось вызовов", step["remaining"])])
        body = (f'<div class="inside"><div class="kicker">ШАГ 0{index + 1} / 05</div>'
                f'<h2>{title}</h2><p>{explanation}</p>{numbers}'
                f'<button type="button" class="jump" data-jump="1,{source}">Открыть '
                f'{FILES[source][0]} <span aria-hidden="true">↗</span></button>'
                f'<div class="rows">{detail}</div></div>')
        content.append((label, body))
    return group("event", "Хронология опыта", content, menu=True, default=1)


def files(root, manifest):
    content = []
    for name, title, start, end, focus in FILES:
        code = (root / "test" / "bundle" / name).read_text(encoding="utf-8")
        lines = code.splitlines()
        first = next(i for i, line in enumerate(lines) if line.startswith(start))
        last = next((i for i, line in enumerate(lines) if end and line.startswith(end)), len(lines))
        snippet = [f'<span class="line{" hit" if focus in lines[i] else ""}">'
                   f'<i>{i + 1}</i>{escape(lines[i])}</span>' for i in range(first, last)]
        label = f'<span class="item"><b>{name.split("/")[-1]}</b><small>{name.split("/")[0]}</small></span>'
        body = (f'<div class="inside"><div class="kicker">КОПИЯ TEST</div><h2>{title}</h2>'
                f'<p class="path">{safe(name)}</p><pre class="code">{"".join(snippet)}</pre>'
                f'<details><summary>Файл целиком</summary><pre>{escape(code)}</pre></details>'
                f'<details><summary>Контрольная сумма</summary><pre>{safe(manifest["files"][name])}'
                f'</pre></details></div>')
        content.append((label, body))
    return group("file", "Файлы проверенной версии", content, menu=True)


def checks(root):
    tested = root / "test"
    product = read(tested / "product.json")
    gateway = read(tested / "harness.json")
    controls = read(tested / "controls.json")
    output = ['<div class="inside"><h2>Независимый TEST</h2>'
              '<p>Каждый сценарий начинается с чистой базы. Откройте строку для проверки чисел.</p>']
    for label, cases, names in (("Служба CI", product["cases"], CASES),
                                ("Шлюз и инструменты", gateway["cases"], GATEWAY)):
        output.append(f'<h3>{label}</h3>')
        for name, title in names.items():
            case = cases[name]
            verdict = "Пройдено" if case["passed"] else "Ошибка"
            if "counts" in case:
                counts = case["counts"]
                data = metrics([("Старты", counts["starts"]), ("Отмены", counts["events"]),
                                ("Доставки", counts["deliveries"])])
                data += raw("Ответы и результаты проверок", dict(actions=case["actions"], checks=case["checks"]))
            else:
                data = raw("Критерии проверки", case["checks"])
            output.append(f'<details><summary><span class="pass">{verdict}</span>'
                          f'<span class="case">{name}</span> {title}</summary>{data}</details>')
    output.append('<h3>Контроль на версиях с дефектом</h3>')
    for key, label in (("old", "Старый исполнитель"), ("duplicate", "Двойная запись в очередь")):
        report = controls[key]
        failed = ", ".join(report["failed"])
        output.append(raw(f"{label}. Обнаружено в {failed}", {
            name: report["cases"][name]["failed"] for name in report["failed"]}))
    output.append('<p>Решение о выпуске остаётся за инженером. Просмотр страницы не меняет состояние TEST.</p></div>')
    return "".join(output)


def render(root, evidence, status, manifest):
    summary = (f'<div class="inside"><h2>Что сохранено</h2>'
               f'<p>Локальный прогон завершён {safe(manifest["finished"][:19].replace("T", " "))} UTC. '
               'Сценарий воспроизводит предложение агента и действия инженера. '
               'Запросы к службе, записи SQLite, запуск процесса и проверки выполнены на этом компьютере.</p>'
               '<p>Сфера проверки включает исходники учебной службы и Harness. Использованы локальные правила '
               'Python. Внешняя модель и OPA в этом прогоне не запускались.</p>'
               + raw("Версии и идентификаторы", dict(release=status["release"], revision=manifest["revision"],
                                                    harness=manifest["harness"], evaluator=manifest["evaluator"],
                                                    evidence=digest(evidence), runtime=manifest["runtime"]))
               + raw("Начало опыта и кандидаты на отмену", dict(initial=evidence["initial"],
                                                                  candidates=evidence["candidates"]))
               + raw("Конфигурация и версии инструментов", evidence["contract"])
               + raw("Итоговый статус TEST", status) + '</div>')
    tabs = group("page", "Рабочее место", [
        ("Ход работы", steps(evidence)), ("Код", files(root, manifest)),
        ("Проверки", checks(root)), ("О прогоне", summary)])
    script = (HERE / "tabs.js").read_text(encoding="utf-8")
    script_hash = b64encode(sha256(script.encode()).digest()).decode()
    final = evidence["final"]
    template = Template((HERE / "page.html").read_text(encoding="utf-8"))
    return template.substitute(script=script, script_hash=script_hash, tabs=tabs,
                               css=(HERE / "style.css").read_text(encoding="utf-8"),
                               run=safe(manifest["run_id"][:10]), version=safe(manifest["revision"][7:17]),
                               state=safe(final["state"]), starts=len(final["starts"]),
                               cancels=len(final["events"]), stops=len(final["interrupts"]))
