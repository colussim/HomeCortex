-- Author: Emmanuel COLUSSI
-- Copyright (c) 2026 Emmanuel COLUSSI
-- SPDX-License-Identifier: MIT

BEGIN;

CREATE TABLE IF NOT EXISTS reusable_answers (
    satellite_id INTEGER NOT NULL,
    context_key TEXT NOT NULL CHECK(length(context_key) = 64),
    answer TEXT NOT NULL CHECK(length(answer) BETWEEN 1 AND 2000),
    expires REAL NOT NULL,
    PRIMARY KEY(satellite_id, context_key)
);

CREATE INDEX IF NOT EXISTS idx_reusable_answers_expiry ON reusable_answers(expires);
INSERT OR IGNORE INTO homecortex_memory_migrations(version) VALUES (2);

COMMIT;
