-- Author: Emmanuel COLUSSI
-- Copyright (c) 2026 Emmanuel COLUSSI
-- SPDX-License-Identifier: MIT

BEGIN IMMEDIATE;
ALTER TABLE explicit_notes ADD COLUMN memory_scope TEXT;
ALTER TABLE explicit_notes ADD COLUMN subject TEXT NOT NULL DEFAULT '';
ALTER TABLE explicit_notes ADD COLUMN source TEXT NOT NULL DEFAULT 'explicit';
ALTER TABLE explicit_notes ADD COLUMN updated_by INTEGER;
UPDATE explicit_notes SET memory_scope=printf('channel:%lld',satellite_id);
CREATE INDEX idx_explicit_notes_scope ON explicit_notes(memory_scope,updated DESC,id DESC);
INSERT INTO homecortex_memory_migrations(version) VALUES (4);
COMMIT;
