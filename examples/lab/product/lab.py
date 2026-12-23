"""Только для автора опыта. Сценарии, снимки, управление версиями и сбоями."""
import json
import threading

from .client import Client, LegacyClient
from .delivery import dispatch, receive
from .executor import Attempt, DIGESTS
from .service import CI
from .store import Store, log


class Gate:
    """Однократная остановка между чтением и условным изменением."""
    def __init__(self):
        self._arrived = threading.Event()
        self._resume = threading.Event()

    def pause(self):
        self._arrived.set()
        if not self._resume.wait(timeout=20):
            raise TimeoutError('Исполнитель не получил сигнал продолжения')

    def wait(self, timeout=5):
        return self._arrived.wait(timeout)

    def release(self):
        self._resume.set()


class DuplicateCI(CI):
    """Только для отрицательного контроля C3. Повторно ставит событие на отправку."""
    @staticmethod
    def _confirmed(db, confirmation_id):
        db.execute('INSERT INTO outbox(event_id) SELECT event_id FROM events '
                   'WHERE confirmation_id=?', (confirmation_id,))
        return CI._confirmed(db, confirmation_id)


def receive_without_ack(store, message):
    receive(store, message)
    raise ConnectionError('Получатель зафиксировал уведомление, ответ потерян')


class Lab:
    def __init__(self, path, *, variant='good', legacy=False):
        if variant not in ('good', 'duplicate'):
            raise ValueError('Ожидался вариант good или duplicate')
        self.store = Store(path)
        self.store.initialize({name: DIGESTS['good'] for name in ('worker-1', 'worker-2')},
                              legacy=legacy)
        self.service = (CI if variant == 'good' else DuplicateCI)(self.store)
        self.client = Client(self.service)
        self.legacy_client = LegacyClient(self.service)

    def read(self, run, *, user='engineer', project='demo', caller='client'):
        return self.service.read(run, user=user, project=project, caller=caller)

    def cancel(self, run, key, *, user='engineer', project='demo', caller='client',
               gate=None, lose_reply=False):
        result = self.service.cancel(run, key, user=user, project=project, caller=caller,
                                     before_update=gate.pause if gate else None)
        if lose_reply:
            raise ConnectionError('Служба обработала запрос, ответ клиенту потерян')
        return result

    def start(self, run, *, project='demo', instance='worker-1', gate=None):
        attempt = Attempt(self.store, project, run, instance)
        return attempt.execute(gate.pause if gate else None)

    def deliver(self, *, lose_ack=False):
        return dispatch(self.store, receive_without_ack if lose_ack else receive)

    def enqueue(self, run, **fields):
        self.service.enqueue(run, **fields)

    def candidates(self, project='demo'):
        return self.service.candidates(project)

    def set_right(self, user, can_cancel, *, project='demo'):
        with self.store.transaction() as db:
            db.execute('INSERT INTO rights VALUES (?,?,?) ON CONFLICT(project,user) '
                       'DO UPDATE SET can_cancel=excluded.can_cancel', (project, user, can_cancel))
            log(db, project, '*', 'right.changed', user=user, can_cancel=can_cancel)

    def migrate(self):
        with self.store.transaction() as db:
            self.store.upgrade(db)
            log(db, '*', '*', 'api.changed', api=2)

    def rollback(self):
        with self.store.transaction() as db:
            db.execute('UPDATE service SET api=1')
            log(db, '*', '*', 'api.changed', api=1)

    def inventory(self):
        with self.store.transaction(write=False) as db:
            return dict(db.execute('SELECT instance,version FROM workers ORDER BY instance'))

    def deploy(self, instance, version):
        if version not in DIGESTS:
            raise ValueError('Ожидалась версия good или old')
        with self.store.transaction() as db:
            if not db.execute('UPDATE workers SET version=? WHERE instance=?',
                              (version, instance)).rowcount:
                raise ValueError('Неизвестный экземпляр')
            db.execute('INSERT INTO deployment(instance,version,digest) VALUES (?,?,?)',
                       (instance, version, DIGESTS[version]))

    def deployments(self):
        with self.store.transaction(write=False) as db:
            return [dict(row) for row in db.execute('SELECT * FROM deployment ORDER BY id')]

    def snapshot(self, run='run-42', *, project='demo'):
        """Согласованный снимок одного запуска в одной транзакции чтения."""
        with self.store.transaction(write=False) as db:
            def rows(sql):
                return [dict(row) for row in db.execute(sql, (project, run))]

            where = ' WHERE project=? AND run=?'
            runs = rows('SELECT * FROM runs' + where)
            if not runs:
                raise KeyError((project, run))
            schema = db.execute('PRAGMA user_version').fetchone()[0]
            view = dict(**runs[0], schema=schema, api=self.store.api(db),
                        queued=runs[0]['state'] == 'queued')
            view['journal'] = []
            for entry in rows('SELECT * FROM journal' + where + ' ORDER BY seq'):
                entry.update(json.loads(entry.pop('detail')))
                view['journal'].append(entry)
            for table in ('starts', 'interrupts'):
                view[table] = rows(f'SELECT * FROM {table}' + where + ' ORDER BY rowid')
            for table in ('events', 'confirmations', 'notifications'):
                sql = f'SELECT * FROM {table}' + where + ' ORDER BY rowid'
                view[table] = rows(sql) if schema >= 2 else []
            for table in ('outbox', 'deliveries'):
                sql = f'SELECT m.* FROM {table} m JOIN events USING(event_id)' + where + ' ORDER BY m.id'
                view[table] = rows(sql) if schema >= 2 else []
            return view
