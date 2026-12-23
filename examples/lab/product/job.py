"""Короткое учебное задание. Свидетельство старта пишет сам дочерний процесс."""
import json
import os
import sqlite3
import sys
from contextlib import closing


def main(path, project, run, attempt, instance, digest):
    pid = os.getpid()
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('INSERT INTO starts VALUES (?,?,?,?,?,?)',
                   (attempt, project, run, instance, digest, pid))
        detail = dict(attempt=attempt, instance=instance, digest=digest, pid=pid)
        db.execute("INSERT INTO journal(project,run,kind,detail) VALUES (?,?,'started',?)",
                   (project, run, json.dumps(detail, sort_keys=True)))


if __name__ == '__main__':
    main(*sys.argv[1:])
