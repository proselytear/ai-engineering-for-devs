# Кто вправе продолжить работу

## Сначала восстановите граф без сервисов

Вам нужны критерии HTTP и версия кода. Их можно подготовить независимо. Условия проверки остаются у инженера. Как только инженер зафиксировал коммит B, можно отдельно поручить два чтения. Последний шаг зависит от обоих заключений и фактического поведения API.

| Работа | Что должно появиться до начала | Чем подтвердить завершение |
|---|---|---|
| P, ручной контроль | B1 и принятая A | Записан прогноз по запросам |
| W, B-write | B1 и принятая A | Человек проверил правку и зафиксировал B |
| S, B-self | W | Самопроверка автора по B |
| R, B-review | W | Отдельный разбор того же коммита |
| G, решение | P, S, R | Человек сопоставил отчёты с запуском B и принял решение |

Выпишите доступные работы в трёх состояниях. Сначала все открыты. Затем автор взял W, а инженер закончил P. Наконец инженер принял версию кода для проверки и закрыл W. Пока W в работе, очередь может быть пустой. После её закрытия появляются S и R. Если S уже закрыта, а R вернула отчёт по старому коммиту, оставьте R в работе. Для повтора сохраните её `task_id` и выдайте новый `run_id`. Исправление самого B требует заново проверить обе стороны.

## Если установлен Beads

Граф проверен на macOS arm64 с [Beads 1.4.0](https://github.com/gastownhall/beads/releases/tag/v1.4.0) (`bd version` показывает `98652e20e`) и [встроенным Dolt](https://raw.githubusercontent.com/gastownhall/beads/v1.4.0/README.md). В macOS или Linux с Homebrew команда `brew install beads` ставит доступную версию. Сверьте `bd version`, `bd init --help` и `bd create --help`. Если параметры отличаются, сначала восстановите очередь по таблице.

Отведите под доску отдельный терминал. В этой оболочке W, S, R обозначают ID Beads. В основном терминале одноимённые переменные относятся к попыткам Harness. Следующие команды из `notes` открывают чистую оболочку только для этого опыта. В ней домашний каталог учебный, Git не ищет родительский проект, а [BEADS_DIR задан явно](https://raw.githubusercontent.com/gastownhall/beads/v1.4.0/cmd/bd/init.go). Начните с нового каталога. При возврате пропустите `mkdir` и повторите вход в оболочку.

```sh
mkdir -p .work/m16/board/data
base="$PWD/.work/m16"
cd "$base/board" && env -i PATH="$PATH" HOME="$base/board" USER=lead \
  GIT_CEILING_DIRECTORIES="$base" BEADS_DIR="$base/board/data/.beads" \
  BEADS_ACTOR=lead /bin/sh
```

Создайте доску и пять задач один раз. В `bd dep add` первой идёт задача, которая ждёт. Запишите полученные ID рядом с обозначениями таблицы. Для продолжения подставьте эти ID в переменные заново.

```sh
bd init --prefix lab --quiet
P=$(bd create "HTTP plan" -t task --silent)
W=$(bd create "B-write" -t task --silent)
S=$(bd create "B-self" -t task --silent)
R=$(bd create "B-review" -t task --silent)
G=$(bd create "Decision" -t task --silent)
printf '%s\n' "$P" "$W" "$S" "$R" "$G"
bd dep add "$S" "$W"
bd dep add "$R" "$W"
bd dep add "$G" "$P"
bd dep add "$G" "$S"
bd dep add "$G" "$R"
bd ready
bd --actor writer update "$W" --claim
bd show "$W"
bd ready
```

Если есть ошибка или отсутствует ID, остановитесь и проверьте `bd list`. Сравните выдачу до и после назначения. У W должны появиться `writer` и `in_progress`. Повторный [захват тем же именем](https://raw.githubusercontent.com/gastownhall/beads/v1.4.0/cmd/bd/update.go) может пройти успешно. Вторую генерацию из этого не выводите.

После записи прогноза выполните `bd close "$P" --reason "HTTP cases recorded"`. Проверьте `bd ready`. Пока W в работе, очередь пуста. Закрыть W можно после фиксации кандидата. В команде ниже замените текст причины полным идентификатором коммита.

В этой оболочке по умолчанию действует `lead`. Задачу W взял `writer`, поэтому попытка закрыть её от имени `lead` в версии 1.4.0 завершается отказом. Сверьте поле `assignee` в `bd show` и укажите того же исполнителя при закрытии. На учебной доске вы сами переключаете роли.

```sh
bd --actor writer close "$W" --reason "Candidate checked for review"
bd ready
bd --actor writer update "$S" --claim
bd --actor reader update "$R" --claim
bd show "$R"
```

В журнале свяжите ID Beads с `B-self` и `B-review`, затем с конкретными попытками Harness. Закройте каждую задачу после проверки оснований соответствующего отчёта.

```sh
bd --actor writer close "$S" --reason "Self review checked"
bd ready
bd --actor reader close "$R" --reason "Independent review checked"
bd ready
```

После S очередь ещё пуста. После R должна появиться G. Теперь инженер сопоставляет отчёты с реальными HTTP-наблюдениями. Запишите исход командой `bd close "$G" --reason "Решение и его основание"`, подставив свой вывод. Убедитесь через `bd ready`, что очередь пуста. Выйдите командой `exit`. После сохранения журнала можно удалить только созданную учебную папку `.work/m16/board`.

## Что увидит координатор в Orca

Сопоставьте факты по одной R. Это учебная последовательность событий без соединения с агентами. Поле `outcome` в `case.json` и `meta.json` относится к локальному решению о завершении разбора. События Orca программа не принимает.

| Канал | Получено | Решение |
|---|---|---|
| Orca | Task T, Dispatch D1, `worker_done failed`, файл недоступен | Устранить причину, создать новую попытку |
| Hermes в Orca Chat | `end_turn` после запроса фоновой проверки | Отчёт пока не получен |
| Orca | Task T, активный Dispatch D2, `worker_done succeeded`, найдено совпадение только по body | Сверить D2, версию и воспроизвести замечание |
| Журнал инженера | Старое сообщение D1 после D2 | Сохранить историю, оставить выбранной D2 |

В [Orca от stablyai 1.4.323](https://github.com/stablyai/orca/releases/tag/v1.4.323) есть экспериментальный [CLI оркестрации](https://orca.dev/docs/cli/orchestration). В установленной среде сначала разберите команды без отправки поручений.

```sh
orca --version
orca orchestration task-create --help
orca orchestration dispatch --help
orca orchestration send --help
orca orchestration brief --help
```

Если в macOS команда отсутствует в PATH, проверьте `/Applications/Orca.app/Contents/Resources/bin/orca --version`. Найдите аргументы для текста задания, исполнителя и связи отчёта с попыткой. Если у вас уже работает отдельный учебный сеанс Orca с оркестрацией, для своей `Task` посмотрите условия через `orca orchestration dispatch-show --task "$T"`. Для существующей попытки получите фактическое поручение через `orca orchestration brief --dispatch "$D"`. Подставьте в T и D свои ID Orca. Сверьте его с `prompt.txt`. Проверьте, не добавился ли вывод автора. `Run` Orca объединяет работы, `run_id` Harness обозначает одну попытку. Связь между ними записывает инженер или его адаптер.

[Orca Chat с Hermes Agent](https://orca.dev/docs/agents/hermes) использует `hermes acp` с Hermes от 0.23.0. В готовом изолированном профиле проверьте `hermes acp --version`. Для нового [delegate_task](https://raw.githubusercontent.com/NousResearch/hermes-agent/v1.1.1/apps/docs/content/en/user-guide/features/delegation.md) определите, что пойдёт в `goal` и `context`. Передайте цель проверки, B1 и снимок контроллера. Даже свежая беседа может иметь унаследованные инструменты. Если они дают доступ к истории автора, такой опыт нельзя считать изолированным. [Конец хода ACP](https://agentclientprotocol.com/protocol/v1/prompt-turn) допускает более поздний ответ фонового исполнителя. Отдельный Dispatch из вызова `delegate_task` не следует. Ни один из этих шагов сам по себе не закрывает задачу Beads.
