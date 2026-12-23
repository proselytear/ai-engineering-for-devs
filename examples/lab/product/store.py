"""Хранилище учебной службы. У каждого вызова собственное соединение."""
import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


APPLICATION_ID = 0x43494C42  # CILB


def log(db, project, run, kind, **detail):
    db.execute(
        'INSERT INTO journal(project,run,kind,detail) VALUES (?,?,?,?)',
        (project, run, kind, json.dumps(detail, sort_keys=True)),
    )


def apply_script(db, filename):
    # executescript может неявно завершить уже открытую транзакцию.
    statement = ''
    for line in Path(__file__).with_name(filename).read_text(encoding='utf-8').splitlines(True):
        statement += line
        if sqlite3.complete_statement(statement):
            db.execute(statement)
            statement = ''
    if statement.strip():
        raise ValueError(f'Незавершённый запрос в {filename}')


class Store:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def transaction(self, *, write=True):
        with closing(sqlite3.connect(self.path, isolation_level=None, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def initialize(self, workers, *, legacy=False):
        with self.transaction() as db:
            app = db.execute('PRAGMA application_id').fetchone()[0]
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if app == APPLICATION_ID and version in (1, 2):
                return
            if app or version or db.execute('SELECT 1 FROM sqlite_master').fetchone():
                raise ValueError('Ожидался пустой файл или база учебной службы CI')
            db.execute(f'PRAGMA application_id={APPLICATION_ID}')
            apply_script(db, 'base.sql')
            for instance, digest in workers.items():
                db.execute("INSERT INTO workers VALUES (?, 'good')", (instance,))
                db.execute("INSERT INTO deployment(instance,version,digest) VALUES (?,'good',?)",
                           (instance, digest))
            if not legacy:
                self.upgrade(db)

    @staticmethod
    def upgrade(db):
        if db.execute('PRAGMA user_version').fetchone()[0] == 1:
            apply_script(db, 'cancel.sql')
        db.execute('UPDATE service SET api=2')

    @staticmethod
    def api(db):
        return db.execute('SELECT api FROM service').fetchone()[0]
