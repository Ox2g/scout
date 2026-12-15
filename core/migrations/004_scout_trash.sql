CREATE TABLE scout_trash (
    id TEXT PRIMARY KEY,
    vault TEXT NOT NULL,
    deleted_at TEXT NOT NULL,
    article TEXT NOT NULL,
    tags TEXT NOT NULL,
    files TEXT NOT NULL
);
