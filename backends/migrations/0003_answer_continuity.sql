-- Author: Emmanuel COLUSSI
-- Copyright (c) 2026 Emmanuel COLUSSI
-- SPDX-License-Identifier: MIT

BEGIN IMMEDIATE;
ALTER TABLE reusable_answers ADD COLUMN history_cursor INTEGER NOT NULL DEFAULT 0;
INSERT INTO homecortex_memory_migrations(version) VALUES (3);
COMMIT;
