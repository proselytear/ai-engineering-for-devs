-- v1. Клиент читает очередь. Исполнитель может занять ожидающий запуск.
CREATE TABLE runs (
    project TEXT NOT NULL, run TEXT NOT NULL,
    branch TEXT NOT NULL, change_id TEXT NOT NULL,
    update_no INTEGER NOT NULL CHECK (update_no > 0),
    revision TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued'
        CHECK (state IN ('queued', 'running', 'cancelled')),
    PRIMARY KEY (project, run)
);
CREATE TABLE rights (
    project TEXT NOT NULL, user TEXT NOT NULL, can_cancel INTEGER NOT NULL,
    PRIMARY KEY (project, user)
);
CREATE TABLE journal (
    seq INTEGER PRIMARY KEY,
    at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    project TEXT NOT NULL, run TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL
);
CREATE TABLE starts (
    attempt TEXT PRIMARY KEY, project TEXT NOT NULL, run TEXT NOT NULL,
    instance TEXT NOT NULL, digest TEXT NOT NULL, pid INTEGER NOT NULL,
    FOREIGN KEY (project, run) REFERENCES runs
);
CREATE TABLE interrupts (
    id INTEGER PRIMARY KEY, project TEXT NOT NULL, run TEXT NOT NULL,
    FOREIGN KEY (project, run) REFERENCES runs
);
CREATE TABLE workers (
    instance TEXT PRIMARY KEY, version TEXT NOT NULL CHECK (version IN ('old','good'))
);
CREATE TABLE deployment (
    id INTEGER PRIMARY KEY, instance TEXT NOT NULL, version TEXT NOT NULL,
    digest TEXT NOT NULL, at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE service (api INTEGER NOT NULL CHECK (api IN (1, 2)));
INSERT INTO service VALUES (1);
INSERT INTO rights VALUES ('demo','engineer',1), ('demo','peer',1), ('demo','viewer',0);
INSERT INTO runs (project,run,branch,change_id,update_no,revision) VALUES
    ('demo','run-42','main','change-1',1,'rev-a'),
    ('demo','run-43','main','change-1',1,'rev-a');
PRAGMA user_version=1;
