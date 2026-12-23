"""Рабочий путь CI. Решение об отмене принимает служба после проверки полномочий."""
from uuid import uuid4

from .store import log


class CI:
    def __init__(self, store):
        self.store = store

    def enqueue(self, run, *, project='demo', branch='main', change_id='change-1',
                update_no=1, revision='rev-a'):
        with self.store.transaction() as db:
            scope = (project, branch, change_id, update_no)
            conflict = db.execute(
                'SELECT 1 FROM runs WHERE project=? AND branch=? AND change_id=? '
                'AND update_no=? AND revision<>?', (*scope, revision)
            ).fetchone()
            if conflict:
                raise ValueError('Одно обновление не может обозначать две ревизии')
            db.execute(
                'INSERT INTO runs (project,branch,change_id,update_no,revision,run) '
                'VALUES (?,?,?,?,?,?)', (*scope, revision, run)
            )
            log(db, project, run, 'queued', update_no=update_no, revision=revision)

    def candidates(self, project='demo'):
        """Рекомендации только для чтения. Порядок прихода событий несущественен."""
        with self.store.transaction(write=False) as db:
            return [row['run'] for row in db.execute("""
                SELECT r.run FROM runs r
                WHERE r.project=? AND r.state='queued' AND EXISTS (
                    SELECT 1 FROM runs latest
                    WHERE latest.project=r.project AND latest.branch=r.branch
                    AND latest.change_id=r.change_id AND latest.revision<>r.revision
                    AND latest.update_no>r.update_no AND latest.update_no=(
                        SELECT MAX(update_no) FROM runs
                        WHERE project=r.project AND branch=r.branch AND change_id=r.change_id
                    )
                ) ORDER BY r.run
            """, (project,))]

    def read(self, run, *, user, project, caller):
        with self.store.transaction() as db:
            access = db.execute('SELECT 1 FROM rights WHERE project=? AND user=?',
                                (project, user)).fetchone()
            if caller not in ('client', 'agent') or not access:
                result = dict(status=403, error='forbidden')
            else:
                row = db.execute('SELECT * FROM runs WHERE project=? AND run=?',
                                 (project, run)).fetchone()
                result = dict(status=200, **row) if row else dict(status=404, error='missing')
            log(db, project, run, 'read', user=user, caller=caller, status=result['status'],
                state=result.get('state'))
            return result

    @staticmethod
    def _allowed(db, project, user, caller):
        return caller == 'client' and db.execute(
            'SELECT 1 FROM rights WHERE project=? AND user=? AND can_cancel=1',
            (project, user)
        ).fetchone() is not None

    @staticmethod
    def _confirmed(db, confirmation_id):
        return dict(status=200, confirmation_id=confirmation_id)

    def cancel(self, run, key, *, user, project, caller, before_update=None):
        with self.store.transaction() as db:
            allowed = self._allowed(db, project, user, caller)
            log(db, project, run, 'cancel.request', user=user, caller=caller, key=key)
            if not allowed:
                log(db, project, run, 'cancel.refused', status=403, key=key)
                return dict(status=403, error='forbidden')
        if before_update:
            before_update()  # Здесь нет открытой транзакции и блокировки очереди.

        with self.store.transaction() as db:
            def reject(status, error):
                log(db, project, run, 'cancel.refused', status=status, key=key, error=error)
                return dict(status=status, error=error)

            if not self._allowed(db, project, user, caller):
                return reject(403, 'forbidden')
            if self.store.api(db) == 1:
                return reject(405, 'cancel_unavailable')
            if not isinstance(key, str) or not key.strip() or len(key) > 128:
                return reject(400, 'invalid_key')

            saved = db.execute('SELECT * FROM confirmations WHERE user=? AND key=?',
                               (user, key)).fetchone()
            if saved:
                if (saved['project'], saved['run']) != (project, run):
                    return reject(409, 'key_reused')
                log(db, project, run, 'cancel.replayed', key=key,
                    confirmation_id=saved['confirmation_id'])
                return self._confirmed(db, saved['confirmation_id'])

            changed = db.execute(
                "UPDATE runs SET state='cancelled' WHERE project=? AND run=? AND state='queued'",
                (project, run)
            ).rowcount
            if not changed:
                if not db.execute('SELECT 1 FROM runs WHERE project=? AND run=?',
                                  (project, run)).fetchone():
                    return reject(404, 'missing')
                return reject(409, 'not_queued')

            confirmation_id, event_id = uuid4().hex, uuid4().hex
            db.execute(
                'INSERT INTO confirmations(user,key,project,run,confirmation_id) VALUES (?,?,?,?,?)',
                (user, key, project, run, confirmation_id)
            )
            db.execute("INSERT INTO events VALUES (?,?,?,'cancelled',?)",
                       (event_id, project, run, confirmation_id))
            db.execute('INSERT INTO outbox(event_id) VALUES (?)', (event_id,))
            log(db, project, run, 'cancel.accepted', key=key, user=user,
                confirmation_id=confirmation_id, event_id=event_id)
            return dict(status=200, confirmation_id=confirmation_id)
