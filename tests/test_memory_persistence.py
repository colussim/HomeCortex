# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Exercise durable SQLite state, isolation, rollback and restart hydration."""

import asyncio
import contextlib
import importlib.util
import io
import os
import sqlite3
import tempfile
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, mock_open, patch

from services.conversation_memory import ConversationMemory
from services.explicit_memory import ExplicitMemoryCapacityError
from services.request_scheduler import ExecutionSettings, RequestScheduler


def load_memory(path):
    config = {"memory": {"db": str(path), "max_history": 3, "adaptive_threshold": 5}}
    spec = importlib.util.spec_from_file_location(
        "isolated_memory",
        Path(os.environ.get("HOMECORTEX_TEST_MEMORY", Path(__file__).parents[1] / "backends/memory.py")),
    )
    module = importlib.util.module_from_spec(spec)
    with (
        patch.dict(
            "sys.modules",
            {
                "dotenv": types.SimpleNamespace(load_dotenv=lambda: None),
                "yaml": types.SimpleNamespace(safe_load=lambda _: config),
            },
        ),
        patch("builtins.open", mock_open(read_data="synthetic config")),
        patch("os.path.exists", return_value=True),
    ):
        spec.loader.exec_module(module)
    module._lang = types.SimpleNamespace(_d={"memory_facts_header": "Synthetic facts"})
    return module


class MemoryPersistenceTests(unittest.TestCase):
    def test_migrations_preserve_legacy_data_and_record_versions(self):
        with contextlib.closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute(
                "CREATE TABLE facts (id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL, "
                "source TEXT, created TEXT DEFAULT (datetime('now')), updated TEXT DEFAULT (datetime('now')))"
            )
            connection.execute("INSERT INTO facts(content, source) VALUES (?, ?)", ("Legacy fact", "user"))
        self.memory.init()
        self.memory.save_explicit_note(1, "Private note")
        self.assertEqual(self.memory.get_facts(), ["Legacy fact"])
        self.memory.close()
        self.memory.init()
        versions = self.memory._conn.execute("SELECT version FROM homecortex_memory_migrations").fetchall()
        self.assertEqual([row[0] for row in versions], [1, 2, 3, 4])
        self.assertEqual(self.memory.list_explicit_notes(1), ["Private note"])
        self.assertEqual(self.memory.get_facts(), ["Legacy fact"])

    def test_missing_migration_never_leaves_an_initialized_connection(self):
        with (
            patch.object(Path, "read_text", side_effect=OSError("Synthetic missing migration")),
            self.assertRaises(OSError),
        ):
            self.memory.init()
        self.assertIsNone(self.memory._conn)
        self.memory.init()
        self.assertEqual(self.memory.list_explicit_notes(1), [])

    def test_explicit_notes_remain_isolated_persistent_and_separate_from_legacy_facts(self):
        self.memory.init()
        self.memory.save_fact("Shared synthetic fact", source="user")
        self.memory.save_fact("Unverified model assertion", source="auto")
        self.memory.save_explicit_note(1, "First private preference")
        self.memory.save_explicit_note(2, "Second private preference")
        self.memory.close()
        self.memory.init()
        self.assertEqual(self.memory.list_explicit_notes(1), ["First private preference"])
        self.assertEqual(self.memory.list_explicit_notes(2), ["Second private preference"])
        self.assertNotIn("First private", " ".join(self.memory.get_facts()))
        self.assertNotIn("private preference", self.memory.build_memory_context())
        self.assertIn("First private preference", self.memory.build_memory_context(1))
        self.assertNotIn("Second private preference", self.memory.build_memory_context(1))
        self.assertNotIn("Unverified model assertion", self.memory.build_memory_context(1))
        self.assertEqual(len(self.memory.list_facts_with_ids()), 2)

    def test_explicit_correction_forgetting_and_duplicates_do_not_touch_other_sources(self):
        self.memory.init()
        self.memory.save_explicit_note(-1, "Earlier note")
        self.memory.save_explicit_note(-1, "Latest note")
        self.memory.save_explicit_note(2, "Other identity")
        self.memory.save_fact("Shared original", source="user")
        self.assertTrue(self.memory.replace_explicit_note(-1, "Revised note"))
        self.assertEqual(self.memory.list_explicit_notes(-1), ["Revised note", "Earlier note"])
        self.memory.save_explicit_note(-1, "Earlier note")
        self.assertEqual(self.memory.list_explicit_notes(-1), ["Earlier note", "Revised note"])
        self.assertTrue(self.memory.forget_explicit_note(-1))
        self.assertEqual(self.memory.list_explicit_notes(-1), ["Revised note"])
        self.assertTrue(self.memory.forget_explicit_note(-1))
        self.assertFalse(self.memory.forget_explicit_note(-1))
        self.assertFalse(self.memory.replace_explicit_note(-1, "No record"))
        self.assertEqual(self.memory.list_explicit_notes(2), ["Other identity"])
        self.assertEqual(self.memory.get_facts(), ["Shared original"])

    def test_explicit_capacity_invalid_inputs_and_sql_data_are_bounded(self):
        self.memory.init()
        for index in range(20):
            self.memory.save_explicit_note(1, str(index))
        self.memory.save_explicit_note(1, "19")
        with self.assertRaises(ExplicitMemoryCapacityError):
            self.memory.save_explicit_note(1, "overflow")
        payload = "literal'); DELETE FROM facts; --"
        self.memory.save_explicit_note(2, payload)
        self.assertEqual(self.memory.list_explicit_notes(2), [payload])
        self.assertEqual(len(self.memory.list_explicit_notes(1)), 20)
        for identity in (True, "1", 2**63):
            with self.assertRaises(ValueError):
                self.memory.list_explicit_notes(identity)
        for content in (None, "", "a" * 501, "bad\x00content"):
            with self.assertRaises(ValueError):
                self.memory.save_explicit_note(3, content)

    def test_explicit_concurrent_writes_and_failed_correction_are_atomic(self):
        self.memory.init()
        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(lambda _: self.memory.save_explicit_note(1, "one durable note"), range(10)))
        self.assertEqual(self.memory.list_explicit_notes(1), ["one durable note"])
        self.memory._conn.execute(
            "CREATE TRIGGER fail_note BEFORE UPDATE OF content ON explicit_notes BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.memory.replace_explicit_note(1, "new content")
        self.assertEqual(self.memory.list_explicit_notes(1), ["one durable note"])
        self.assertFalse(self.memory._conn.in_transaction)

    def test_concurrent_scheduled_turns_keep_cache_and_sqlite_isolated(self):
        self.memory.init()
        cache = ConversationMemory(self.memory, max_turns=3)

        def turn(identity, value):
            previous = list(cache.get(identity))
            self.assertTrue(all(str(identity) in row["content"] for row in previous))
            cache.append(identity, "user", value)
            cache.append(identity, "assistant", value)
            self.memory.save_exchange(identity, value, value)

        async def exercise():
            scheduler = RequestScheduler(ExecutionSettings())
            try:
                await asyncio.gather(
                    scheduler.run(1, turn, 1, "1 first"),
                    scheduler.run(2, turn, 2, "2 first"),
                )
                await asyncio.gather(
                    scheduler.run(1, turn, 1, "1 second"),
                    scheduler.run(2, turn, 2, "2 second"),
                )
            finally:
                await scheduler.aclose()

        asyncio.run(exercise())
        for identity in [1, 2]:
            rows = self.memory.get_history(identity)
            self.assertEqual(len(rows), 4)
            self.assertTrue(all(str(identity) in row["content"] for row in rows))

    def test_shared_notes_retain_provenance_and_do_not_share_histories(self):
        from services.natural_memory import MemoryPolicy

        self.memory.init()
        self.memory.save_explicit_note(1, "Existing selected note")
        self.memory.save_explicit_note(3, "Existing private note")
        self.memory.close()
        self.memory.MEMORY_POLICY = MemoryPolicy((1, 2), True)
        self.memory.init()
        self.assertEqual(self.memory.list_explicit_notes(2), ["Existing selected note"])
        self.memory.save_explicit_note(1, "I like tea", subject="Camille", source="conversation")
        self.memory.save_explicit_note(2, "I like tea", subject="Camille", source="conversation")
        self.assertEqual(self.memory.list_explicit_notes(2), ["Camille: I like tea", "Existing selected note"])
        row = self.memory._conn.execute("SELECT satellite_id,subject,source,updated_by FROM explicit_notes WHERE subject=?", ("Camille",)).fetchone()
        self.assertEqual(tuple(row), (1, "Camille", "conversation", 2))
        self.memory.save_explicit_note(2, "I like tea", subject="Alex", source="conversation")
        self.assertEqual(len(self.memory.list_explicit_notes(1)), 3)
        self.assertEqual(self.memory.list_explicit_notes(3), ["Existing private note"])
        self.memory.save_exchange(1, "Private channel one", "Reply")
        self.assertEqual(self.memory.get_history(2), [])
        self.assertIn("Camille: I like tea", self.memory.build_factual_memory_context(2))
        self.assertNotIn("Private channel one", self.memory.build_memory_context(2))
        self.assertNotIn("Camille", self.memory.build_memory_context(3))
        self.assertTrue(self.memory.replace_explicit_note(2, "I prefer coffee"))
        row = self.memory._conn.execute("SELECT satellite_id,updated_by,subject,source FROM explicit_notes WHERE content=?", ("I prefer coffee",)).fetchone()
        self.assertEqual(tuple(row), (2, 2, "Alex", "conversation"))
        self.assertTrue(self.memory.forget_explicit_note(1))
        self.memory.close()
        self.memory.init()
        self.assertEqual(len(self.memory.list_explicit_notes(2)), 2)
        self.memory.close()
        self.memory.MEMORY_POLICY = MemoryPolicy((2,), True)
        self.memory.init()
        self.assertEqual(self.memory.list_explicit_notes(1), [])
        self.assertEqual(len(self.memory.list_explicit_notes(2)), 2)

    def test_notes_written_by_rolled_back_source_receive_a_scope_on_restart(self):
        from services.natural_memory import MemoryPolicy

        self.memory.init()
        self.memory._conn.execute("INSERT INTO explicit_notes(satellite_id,content,updated) VALUES (?,?,?)", (1, "Synthetic older writer", "2026-01-01"))
        self.memory._conn.commit()
        self.memory.close()
        self.memory.MEMORY_POLICY = MemoryPolicy((1, 2), True)
        self.memory.init()
        self.assertEqual(self.memory.list_explicit_notes(2), ["Synthetic older writer"])

    def test_shared_capacity_and_simultaneous_writes_are_atomic(self):
        from services.natural_memory import MemoryPolicy

        self.memory.MEMORY_POLICY = MemoryPolicy((1, 2), True)
        self.memory.init()
        def save(index):
            self.memory.save_explicit_note(1 if index % 2 else 2, "Synthetic note " + str(index))
        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(save, range(200)))
        self.assertEqual(len(self.memory.list_explicit_notes(1)), 200)
        self.memory.save_explicit_note(2, "Synthetic note 0")
        with self.assertRaises(ExplicitMemoryCapacityError):
            self.memory.save_explicit_note(2, "Overflow")
        self.assertTrue(self.memory.forget_explicit_note(1))
        self.memory.save_explicit_note(2, "After forgetting")
        for subject, source in [(None, "conversation"), ("x" * 121, "conversation"), ("Bad\nName", "conversation"), ("Camille", "model")]:
            with self.assertRaises(ValueError):
                self.memory.save_explicit_note(1, "Synthetic content", subject=subject, source=source)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary.name) / "memory.db"
        self.memory = load_memory(self.path)

    def tearDown(self):
        self.memory.close()
        self.temporary.cleanup()

    def test_manage_shared_and_private_notes_by_revision(self):
        from services.natural_memory import MemoryPolicy

        db = self.memory
        db.MEMORY_POLICY = MemoryPolicy((1, 2), True)
        db.init()
        db.save_explicit_note(1, "Example", subject="Alex", source="conversation")
        db.save_explicit_note(3, "Private")
        db.save_exchange(1, "First", "Reply")
        db.save_explicit_note(1, "Other", subject="Alex")
        one = db.list_chat_memories(2, 0)
        self.assertEqual([r["content"] for r in one["items"]], ["Other", "Example"])
        item = one["items"][1]
        self.assertEqual((item["subject"], item["scope"]), ("Alex", "shared"))
        self.assertEqual(db.list_chat_memories(3, 0)["items"][0]["scope"], "personal")

        def change(identity, value):
            return db.change_chat_memory(identity, item["key"], item["revision"], value)

        self.assertEqual(change(3, None), 404)
        self.assertEqual(change(3, "Wrong"), 404)
        self.assertEqual(change(1, "Other"), 409)
        self.assertEqual(change(2, "Corrected"), 204)
        self.assertEqual(change(1, "Stale"), 412)
        self.assertEqual(change(1, None), 412)
        db.close()
        db.init()
        self.assertEqual(db.list_explicit_notes(1), ["Alex: Corrected", "Alex: Other"])
        latest = db.list_chat_memories(2, 0)["items"][0]
        self.assertEqual(
            db.change_chat_memory(1, latest["key"], latest["revision"], None), 204
        )
        self.assertEqual(db.list_explicit_notes(2), ["Alex: Other"])
        self.assertEqual(db.list_explicit_notes(3), ["Private"])
        self.assertEqual(len(db.get_history(1)), 2)

    def test_manage_facts_and_pagination(self):
        db = self.memory
        db.init()
        db.save_fact("Automatic fact", source="auto")
        db.save_fact("Global fact")
        db.save_explicit_note(1, "Another item")
        items = {r["scope"]: r for r in db.list_chat_memories(1, 0)["items"]}
        self.assertEqual(set(items), {"automatic", "global", "personal"})
        automatic = items["automatic"]
        self.assertEqual(
            db.change_chat_memory(
                1, automatic["key"], automatic["revision"], "New value"
            ),
            204,
        )
        self.assertNotIn("New value", db.build_factual_memory_context(1))
        fact = items["global"]
        self.assertEqual(
            db.change_chat_memory(1, fact["key"], fact["revision"], None), 204
        )
        self.assertEqual(db.get_facts(), ["New value"])
        self.assertEqual(db.list_explicit_notes(1), ["Another item"])
        for offset in range(40):
            db.save_fact(f"Item {offset}")
        self.assertTrue(db.list_chat_memories(1, 0)["more"])
        self.assertEqual(len(db.list_chat_memories(1, 40)["items"]), 2)
        with self.assertRaises(ValueError):
            db.list_chat_memories(1, -1)
        for key in ["note-0", "bad-1", "fact-9223372036854775808"]:
            with self.assertRaises(ValueError):
                db.change_chat_memory(1, key, "invalid", None)

    def test_init_is_idempotent_and_existing_rows_survive_reopen(self):
        self.memory.init()
        first = self.memory._conn
        self.memory.init()
        self.assertIs(first, self.memory._conn)
        self.memory.save_fact("Synthetic durable fact", source="test")
        self.memory.save_exchange(1, "question", "reply")
        self.memory.track_query("synthetic query")
        self.memory.close()
        self.memory.init()
        self.assertEqual(self.memory.get_facts(), ["Synthetic durable fact"])
        self.assertEqual(
            self.memory.get_history(1),
            [
                {"role": "user", "content": "question"},
                {"role": "assistant", "content": "reply"},
            ],
        )
        self.assertEqual(self.memory.get_stats()[0]["count"], 1)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_existing_broad_permissions_are_restricted(self):
        self.memory.init()
        self.memory.close()
        self.path.chmod(0o644)
        self.memory.init()
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_writes_require_initialization_instead_of_silent_data_loss(self):
        for operation in [
            lambda: self.memory.save_fact("fact"),
            lambda: self.memory.save_exchange(1, "q", "a"),
            lambda: self.memory.track_query("question"),
        ]:
            with self.assertRaises(RuntimeError):
                operation()

    def test_history_retention_is_bounded_and_separate_per_identity(self):
        self.memory.init()
        self.memory.save_exchange(2, "other question", "other reply")
        for index in range(5):
            self.memory.save_exchange(1, f"question {index}", f"reply {index}")
        history = self.memory.get_history(1, limit=99)
        self.assertEqual(
            [v["content"] for v in history],
            [
                v
                for index in range(2, 5)
                for v in (f"question {index}", f"reply {index}")
            ],
        )
        self.assertEqual(len(self.memory.get_history(2)), 2)

    def test_exchange_rolls_back_both_rows_on_assistant_write_error(self):
        self.memory.init()
        self.memory._conn.execute(
            "CREATE TRIGGER fail_reply BEFORE INSERT ON history WHEN NEW.role='assistant' BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.memory.save_exchange(1, "question", "reply")
        self.assertEqual(self.memory.get_history(1), [])
        self.assertFalse(self.memory._conn.in_transaction)
        self.memory._conn.execute("DROP TRIGGER fail_reply")
        self.memory.save_exchange(1, "question", "reply")
        self.assertEqual(len(self.memory.get_history(1)), 2)

    def test_parallel_updates_do_not_lose_counts_or_mix_transactions(self):
        self.memory.init()
        with ThreadPoolExecutor(max_workers=4) as executor:
            list(
                executor.map(
                    lambda _: self.memory.track_query("same synthetic query"), range(20)
                )
            )
        self.assertEqual(self.memory.get_stats()[0]["count"], 20)

    def test_fact_updates_and_deletion_are_durable_without_content_logging(self):
        self.memory.init()
        with (
            contextlib.redirect_stdout(io.StringIO()) as stdout,
            self.assertLogs("isolated_memory", level="INFO") as logs,
        ):
            self.memory.save_fact("Synthetic unique prefix for fact one", source="test")
            self.memory.save_fact("Synthetic unique prefix for fact two", source="test")
        self.assertEqual(len(self.memory.get_facts()), 1)
        self.assertNotIn("Synthetic unique", stdout.getvalue() + str(logs.output))
        identifier = self.memory.list_facts_with_ids()[0]["id"]
        self.memory.delete_fact(identifier)
        self.memory.close()
        self.memory.init()
        self.assertEqual(self.memory.get_facts(), [])

    def test_corrupt_database_does_not_publish_an_initialized_connection(self):
        self.path.write_bytes(b"not a SQLite database")
        with self.assertRaises(sqlite3.DatabaseError):
            self.memory.init()
        self.assertIsNone(self.memory._conn)
        self.assertEqual(self.path.read_bytes(), b"not a SQLite database")

    def test_symlink_and_nonpersistent_configuration_are_rejected(self):
        target = Path(self.temporary.name) / "target.db"
        target.touch()
        self.path.symlink_to(target)
        with self.assertRaises(OSError):
            self.memory.init()
        self.memory.DB_PATH = ":memory:"
        with self.assertRaises(ValueError):
            self.memory.init()

    def test_invalid_read_limits_and_retention_are_rejected(self):
        self.memory.init()
        for limit in [-1, True, "2"]:
            with self.assertRaises(ValueError):
                self.memory.get_history(1, limit=limit)
            with self.assertRaises(ValueError):
                self.memory.get_stats(limit)
        self.assertEqual(self.memory.get_history(1, limit=0), [])
        self.memory.close()
        self.memory.MAX_HISTORY = 0
        with self.assertRaises(ValueError):
            self.memory.init()

    def test_fresh_connection_and_cache_restore_exact_history_after_restart(self):
        self.memory.init()
        self.memory.save_fact("Synthetic persistent value", source="test")
        self.memory.save_exchange(1, "remember code A", "OK")
        self.memory.save_exchange(2, "remember code B", "OK")
        self.memory.close()
        restarted = load_memory(self.path)
        restarted.init()
        try:
            cache = ConversationMemory(restarted, max_turns=2)
            self.assertEqual(cache.get(1)[0]["content"], "remember code A")
            self.assertEqual(cache.get(2)[0]["content"], "remember code B")
            self.assertIn(
                "Synthetic persistent value", restarted.build_memory_context()
            )
            cache.clear(1)
            restarted.close()
            restarted.init()
            fresh = ConversationMemory(restarted, max_turns=2)
            self.assertEqual(list(fresh.get(1)), [])
            self.assertEqual(len(fresh.get(2)), 2)
        finally:
            restarted.close()


class ConversationCacheTests(unittest.TestCase):
    def test_cold_load_once_and_append_do_not_duplicate_durable_rows(self):
        store = Mock()
        store.get_history.return_value = [
            {"role": "user", "content": "old"},
            {"role": "assistant", "content": "reply"},
        ]
        cache = ConversationMemory(store, max_turns=2)
        cache.append(1, "user", "new")
        cache.get(1)
        store.get_history.assert_called_once_with(1, limit=2)
        self.assertEqual(len(cache.get(1)), 3)

    def test_failed_durable_clear_preserves_the_cache(self):
        store = Mock()
        store.get_history.return_value = [{"role": "user", "content": "old"}]
        store.clear_history.side_effect = sqlite3.OperationalError("locked")
        cache = ConversationMemory(store, max_turns=2)
        before = list(cache.get(1))
        with self.assertRaises(sqlite3.OperationalError):
            cache.clear(1)
        self.assertEqual(list(cache.get(1)), before)

    def test_invalid_cache_size_is_rejected(self):
        for size in [0, -1, True]:
            with self.assertRaises(ValueError):
                ConversationMemory(Mock(), max_turns=size)
