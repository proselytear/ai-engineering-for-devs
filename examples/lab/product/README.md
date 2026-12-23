# Отмена ожидающей сборки

У правки две сборки, `run-42` и `run-43`. У них совпадают проект `demo`, ветка `main`, правка `change-1`, номер обновления 1 и ревизия `rev-a`. Инженер выбирает один запуск. Если исполнитель уже занял его, работа продолжается. Если подтверждение отмены потерялось, инженер повторяет запрос с прежним ключом.

Цель опыта состоит в том, чтобы отличить решение службы, старт процесса и получение уведомления. Прогнозируйте их раздельно. Перед запуском запишите ожидаемый ответ, состояние, занятость очереди, число стартов, событий, записей на отправку и видимых уведомлений.

## Первый запуск

Работайте из каталога `lab`. Нужны Python 3.11 или новее со стандартным модулем SQLite и возможность создать дочерний процесс. Сеть и учётная запись не требуются. В примерах `python3` обозначает выбранный интерпретатор. В терминале с POSIX shell создайте отдельный рабочий каталог.

```sh
python3 --version
: "${work:=$(mktemp -d)}"
python3 -B -m product --db "$work/queue.db" read
python3 -B -m product --db "$work/queue.db" cancel --key cancel-7 --caller agent
python3 -B -m product --db "$work/queue.db" cancel --key cancel-7
python3 -B -m product --db "$work/queue.db" --run run-43 read
python3 -B -m product --db "$work/queue.db" snapshot
```

Первая команда чтения создаст снимок очереди. Без `--run` выбран `run-42`. Служба вернёт агенту 403, инженеру 200 и `confirmation_id`. Проверьте, остался ли сосед в очереди. Каждый файл хранит отдельный опыт. Для повтора с чистыми данными создайте новый каталог. После работы можно удалить созданный временный каталог со своими учебными файлами.

## Два порядка событий и потеря ответа

```sh
python3 -B -m product --db "$work/c1.db" demo C1
python3 -B -m product --db "$work/c2.db" demo C2
python3 -B -m product --db "$work/c3.db" demo C3
```

Команда `demo` использует два потока в C1 и C2. Точка синхронизации сообщает о достижении нужного шага и ждёт разрешения. Истечение тайм-аута означает сбой опыта. Порядок задаётся сигналами. В C3 тренажёр скрывает ответ после фиксации результата и повторяет запрос. Все три команды оставляют доставку под вашим управлением.

| Случай | Где остановиться | Как сверить JSON |
|---|---|---|
| C1 | После чтения `queued` исполнителем, до захвата. Зафиксировать отмену | `cancel.status=200`, `state=cancelled`, `queued=false`, `start.rows=0`. Список `starts` пуст. В `events` и `outbox` по записи |
| C2 | После приёма запроса на отмену, до изменения. Дать исполнителю стартовать | `cancel.status=409`, `state=running`, `queued=false`. Один PID в `starts`. Пустые `interrupts`, `events`, `outbox` и `notifications` |
| C3 | После принятия отмены и до ответа. Повторить `cancel-7` | `first` совпадает с `retry.confirmation_id`. В `confirmations`, `events` и `outbox` по записи |

Изучите `snapshot.journal` в порядке `seq`. Связывайте `queue.read`, `claim` и `started` по `attempt`, `instance` и `digest`. PID пишет само короткое задание [job.py](job.py). Оно подтверждает запуск дочернего процесса и завершается. Сборка остаётся в состоянии `running`, её дальнейшее выполнение здесь не моделируется.

## Доставка с повтором

```sh
python3 -B -m product --db "$work/c3.db" deliver --lose-ack
python3 -B -m product --db "$work/c3.db" snapshot
python3 -B -m product --db "$work/c3.db" deliver
python3 -B -m product --db "$work/c3.db" snapshot
```

Первую команду выполните отдельно. Код выхода 2 означает запланированную потерю ответа. У получателя уже есть уведомление, а отправитель видит `pending`. После повтора сверяйте `event_id`. Две попытки в `deliveries` должны дать одну строку в `notifications` и статус `sent` в `outbox`. Получатель и отправитель используют разные транзакции в одном локальном файле. Для аналогичной потери ответа самой службы есть `cancel --key cancel-7 --lose-reply` на свежей очереди. Повторите без `--lose-reply`.

## Рекомендация и решение

```sh
python3 -B -m product --db "$work/pick.db" --run side enqueue --branch side --update-no 9 --revision rev-z
python3 -B -m product --db "$work/pick.db" candidates
python3 -B -m product --db "$work/pick.db" --run latest enqueue --update-no 3 --revision rev-c
python3 -B -m product --db "$work/pick.db" --run late enqueue --update-no 2 --revision rev-b
python3 -B -m product --db "$work/pick.db" candidates
python3 -B -m product --db "$work/pick.db" start
python3 -B -m product --db "$work/pick.db" cancel --key cancel-7
```

Соседняя ветка не меняет список. Для каждой правки одного проекта и ветки действует наибольший номер обновления источника. Список содержит ожидающие запуски прежних обновлений с отличающейся ревизией. Запоздалое событие не сделает `latest` устаревшим. Список ничего не отменяет. Между рекомендацией и решением инженера в опыте уже состоялся старт. Объясните ответ по C2.

## Старый клиент и возврат

```sh
python3 -B -m product --db "$work/upgrade.db" legacy-init
python3 -B -m product --db "$work/upgrade.db" legacy-read
python3 -B -m product --db "$work/upgrade.db" migrate
python3 -B -m product --db "$work/upgrade.db" legacy-read
python3 -B -m product --db "$work/upgrade.db" cancel --key cancel-7
python3 -B -m product --db "$work/upgrade.db" rollback
python3 -B -m product --db "$work/upgrade.db" legacy-read
python3 -B -m product --db "$work/upgrade.db" cancel --key cancel-7
python3 -B -m product --db "$work/upgrade.db" migrate
python3 -B -m product --db "$work/upgrade.db" cancel --key cancel-7
```

Сравните ответ старого клиента до и после миграции. Схема 2 расширяет схему 1. Возврат к API 1 отключает приём отмены с кодом 405 и сохраняет расширенную схему. Прежняя отмена видна старому клиенту, очередь доставки доступна, отложенные задания не воскресают. После возврата API 2 сравните идентификаторы подтверждений. Это проверка совместимости режимов одного учебного приложения.

## Что доступно участникам

* [Клиент](client.py) читает состояние и передаёт запрос. Доступны `engineer` и `peer` с правом отмены, `viewer` с правом чтения. Агент получает только разрешённое чтение. Введённые через CLI роли служат входами опыта. Они не удостоверяют личность пользователя.
* [Служба](service.py) проверяет полномочия при каждом обращении. Для пользователя и ключа она сравнивает проект и запуск, затем возвращает сохранённое подтверждение. Ключ содержит от 1 до 128 символов и не может состоять только из пробелов. Конфликт параметров или новый ключ после отмены дают 409. В этом опыте подтверждения хранятся до удаления базы. Поведение после истечения срока хранения вне опыта.
* [Исполнитель](executor.py) конкурирует за одну строку `queued`. Служба сохраняет переход, подтверждение, событие и запись на отправку в одной транзакции. [Доставка](delivery.py) происходит после неё. Состояние очереди определяется полем `state`.
* [Пульт опыта](lab.py) создаёт сценарии, меняет состав исполнителей и выдаёт полные снимки. Он предназначен для владельца стенда. Прямой вызов `Lab` обходит внешний шлюз действий. Этот локальный процесс с общим доступом к файлам не обеспечивает изоляцию недоверенного кода. Режимы потери ответа моделируют сбой на границе вызова через `ConnectionError`, сетевой сервер не запускается.

## Отрицательный контроль после своей попытки

```sh
python3 -B -m product --db "$work/bad.db" --variant duplicate demo C3
python3 -B -m product --db "$work/incident.db" --instance worker-2 deploy old
python3 -B -m product --db "$work/incident.db" --instance worker-2 demo C1
python3 -B -m product --db "$work/incident.db" inventory
python3 -B -m product --db "$work/incident.db" --instance worker-2 deploy good
python3 -B -m product --db "$work/incident.db" --instance worker-2 --run run-43 demo C1
python3 -B -m unittest discover -s product/tests -v
```

Вариант `duplicate` действует на один вызов программы. Найдите лишнюю запись на отправку при одном событии. Смена исполнителя хранится в базе. Сравните результат захвата с PID процесса, привяжите его к версии по SHA-256 файла исполнителя и проверьте восстановление на соседнем запуске. История предыдущего старта должна сохраниться. Успех тестов включает обнаружение обоих дефектов. [Проверяющий](../verification/) оценивает кандидата отдельно.
