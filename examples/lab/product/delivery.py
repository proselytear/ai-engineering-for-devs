"""У получателя отдельная транзакция. Пропущенный ответ допускает повтор."""
from .store import log


def receive(store, message):
    event_id = message['event_id']
    project, run = message['project'], message['run']
    with store.transaction() as db:
        db.execute('INSERT INTO deliveries(event_id,outbox_id) VALUES (?,?)',
                   (event_id, message['id']))
        added = db.execute(
            'INSERT INTO notifications VALUES (?,?,?,?) ON CONFLICT(event_id) DO NOTHING',
            (event_id, project, run, message['kind'])
        ).rowcount
        log(db, project, run, 'received', event_id=event_id, added=bool(added))
        return dict(event_id=event_id, added=bool(added))


def dispatch(store, receiver):
    with store.transaction(write=False) as db:
        if db.execute('PRAGMA user_version').fetchone()[0] < 2:
            return None
        message = db.execute("""
            SELECT o.id, e.* FROM outbox o JOIN events e USING(event_id)
            WHERE o.status='pending' ORDER BY o.id LIMIT 1
        """).fetchone()
    if not message:
        return None

    ack = receiver(store, message)
    if ack['event_id'] != message['event_id']:
        raise ValueError('Получен ответ на другое событие')
    with store.transaction() as db:
        db.execute("UPDATE outbox SET status='sent' WHERE id=?", (message['id'],))
        log(db, message['project'], message['run'], 'ack', event_id=message['event_id'])
    return ack
