"""Одна попытка захвата. Версия привязана к экземпляру при чтении очереди."""
import hashlib
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from . import worker, worker_old
from .store import log


VERSIONS = {'good': worker, 'old': worker_old}
DIGESTS = {version: hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest()
           for version, module in VERSIONS.items()}


class Attempt:
    def __init__(self, store, project, run, instance):
        self.store, self.project, self.run = store, project, run
        self.instance = instance
        self.id = uuid4().hex

    def execute(self, after_read=None):
        with self.store.transaction() as db:
            row = db.execute('SELECT version FROM workers WHERE instance=?',
                             (self.instance,)).fetchone()
            if not row:
                raise ValueError('Неизвестный экземпляр')
            version = row['version']
            self.identity = dict(attempt=self.id, instance=self.instance,
                                 version=version, digest=DIGESTS[version])
            job = db.execute('SELECT state FROM runs WHERE project=? AND run=?',
                             (self.project, self.run)).fetchone()
            state = job['state'] if job else 'missing'
            log(db, self.project, self.run, 'queue.read', **self.identity, state=state)
        if state != 'queued':
            return dict(rows=0, started=False)
        if after_read:
            after_read()
        return VERSIONS[version].execute(self)

    def claim(self):
        with self.store.transaction() as db:
            rows = db.execute(
                "UPDATE runs SET state='running' WHERE project=? AND run=? AND state='queued'",
                (self.project, self.run)
            ).rowcount
            log(db, self.project, self.run, 'claim', **self.identity, rows=rows)
            return rows

    def launch(self):
        subprocess.run(
            [sys.executable, '-I', '-B', str(Path(__file__).with_name('job.py')),
             str(self.store.path), self.project, self.run, self.id, self.instance,
             self.identity['digest']], check=True, timeout=20
        )
