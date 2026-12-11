-- Author: Emmanuel COLUSSI
-- Copyright (c) 2026 Emmanuel COLUSSI
-- SPDX-License-Identifier: MIT

BEGIN;

CREATE TABLE IF NOT EXISTS explicit_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    satellite_id INTEGER NOT NULL,
    content TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT (datetime('now')),
    updated TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_explicit_notes_identity
ON explicit_notes(satellite_id, updated DESC, id DESC);

CREATE TABLE IF NOT EXISTS homecortex_memory_migrations (
    version INTEGER PRIMARY KEY,
    applied TEXT NOT NULL DEFAULT (datetime('now'))
);

INSERT OR IGNORE INTO homecortex_memory_migrations(version) VALUES (1);

COMMIT;
