# Spec Kit в учебной копии

Все команды выполняйте из `notes`. Нужны Python 3.11+ и [Specify CLI 1.1.1](https://github.com/github/spec-kit/releases/tag/v1.1.1). Лекция показывает принципы на 1.5.1. Здесь используем инструкции, шаблоны и Python-сценарии именно 1.1.1. Для другого выпуска имена, параметры и поведение могут отличаться.

## Подготовка

Сначала выполните `python3 course.py start m06`. Если уже установлен Specify, проверьте `specify --version`. При ответе `specify 1.1.1` перейдите сразу к инициализации.

Иначе создайте отдельное окружение, если каталог `.work/m06/venv` свободен. Установка [пакета с PyPI](https://pypi.org/project/specify-cli/1.1.1/) требует сети. Не заменяйте установленный глобально инструмент.

```sh
python3 -m venv .work/m06/venv
.work/m06/venv/bin/python -m pip --isolated --disable-pip-version-check install --no-cache-dir --timeout 30 --retries 2 specify-cli==1.1.1
.work/m06/venv/bin/specify --version
```

В Windows вместо `.work/m06/venv/bin/python` и `.work/m06/venv/bin/specify` укажите `.work\m06\venv\Scripts\python.exe` и `.work\m06\venv\Scripts\specify.exe`. Если запуск Python называется иначе, используйте его во всех командах. При недоступности пакета продолжайте по ручному маршруту из [занятия](README.md).

## Что выполняется локально

```sh
python3 units/m06/kit.py init
```

[kit.py](kit.py) сначала ищет Specify в выделенном окружении, затем в PATH. Он запускает `specify init kit --integration generic --integration-options="--commands-dir commands" --script py --non-interactive` из `.work/m06`. Установленный CLI разворачивает встроенные материалы. В новый каталог `kit` добавляются копии только `app/pom.xml` и `app/src/main/java/notes/NotesController.java`. Это материал для анализа. Запускать Java из этой копии не нужно. Общую папку `notes` инициализировать нельзя.

Откройте `.work/m06/kit/commands`. Файлы `speckit.constitution.md`, `speckit.specify.md`, `speckit.clarify.md`, `speckit.plan.md`, `speckit.tasks.md` и `speckit.analyze.md` содержат инструкции для помощника. В режиме generic с обычным текстовым чатом роль посредника берёте на себя. Вы читаете инструкцию этапа, отбираете нужные разделы, передаёте текст модели и сохраняете проверенный результат. Имена этапов нельзя вводить в терминал как команды. Подключение чата, чтение ваших файлов и вызов модели автоматически не происходят. Это сокращённый ручной проход по [процессу Spec Kit](https://github.com/github/spec-kit/blob/v1.1.1/README.md#spec-driven-development).

Порядок действий указан в README. Не выполняйте все этапы подряд с пустыми шаблонами.

| Аргумент kit.py | Что делает программа | Что остаётся человеку |
|---|---|---|
| `init` | Подготавливает копию и шаблон `.specify/memory/constitution.md` | Утвердить общий принцип |
| `specify` | Вызывает `create_new_feature.py`. Создаёт `specs/001-note-title/spec.md` и указатель `.specify/feature.json` | Подготовить черновик, затем провести Clarify и обновить тот же файл |
| `plan` | Через `setup_plan.py` помещает шаблон плана рядом со спецификацией | Вывести план из условий и карты вызовов |
| `tasks` | Получает содержимое шаблона от `setup_tasks.py`. Сам kit.py записывает его в новый `tasks.md` | Связать действия с исходами и проверками |
| `check` | Вызывает `check_prerequisites.py --json --require-spec --require-tasks --include-tasks` | Провести [Analyze](https://github.com/github/spec-kit/blob/v1.1.1/templates/commands/analyze.md) по содержанию в режиме чтения |

Названия в первом столбце принадлежат учебному скрипту. Механические действия инициализации и выпуска шаблонов не включают Implement. У каждого вызова внешней команды из скрипта есть лимит 30 секунд. Пустой по смыслу шаблон тоже может пройти проверку наличия.

## После перерыва

Если каталог уже создан, повторный `init` остановится. Откройте `.work/m06/kit/.specify/feature.json`, если он есть. После Specify ожидается `feature_directory` со значением `specs/001-note-title`. Продолжите с первого незавершённого текста. После изменения исходников заново сверьте карту и копию контроллера с версией М05.

Перед очисткой перенесите свои документы и принятый принцип в `.work/m06/A1`. При необходимости удалите вручную только созданные здесь `.work/m06/kit` и `.work/m06/venv`, предварительно убедившись, что в них больше нет нужных материалов. Не удаляйте журнал и документы передачи.
