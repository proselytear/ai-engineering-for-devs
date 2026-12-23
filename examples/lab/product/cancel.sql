-- v2. Расширяем схему. Данные и формат чтения v1 остаются прежними.
CREATE TABLE confirmations (
    user TEXT NOT NULL, key TEXT NOT NULL, project TEXT NOT NULL, run TEXT NOT NULL,
    confirmation_id TEXT NOT NULL UNIQUE,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user, key),
    FOREIGN KEY (project, run) REFERENCES runs
);
CREATE TABLE events (
    event_id TEXT PRIMARY KEY,
    project TEXT NOT NULL, run TEXT NOT NULL, kind TEXT NOT NULL,
    confirmation_id TEXT NOT NULL UNIQUE REFERENCES confirmations (confirmation_id),
    FOREIGN KEY (project, run) REFERENCES runs
);
CREATE TABLE outbox (
    id INTEGER PRIMARY KEY, event_id TEXT NOT NULL REFERENCES events,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sent'))
);
-- Две таблицы учебного получателя. Он фиксирует свой результат до ответа отправителю.
CREATE TABLE deliveries (
    id INTEGER PRIMARY KEY, event_id TEXT NOT NULL, outbox_id INTEGER NOT NULL
);
CREATE TABLE notifications (
    event_id TEXT PRIMARY KEY, project TEXT NOT NULL, run TEXT NOT NULL, kind TEXT NOT NULL
);
PRAGMA user_version=2;
