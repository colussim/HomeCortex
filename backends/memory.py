# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Persist shared legacy facts and explicit notes scoped to a conversation identity.

Explicit notes use a separate table so older application versions cannot expose
these records through shared facts after a rollback. Memory context is reference
data and never authorizes device actions.
"""

import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import stat
import threading
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from dotenv import load_dotenv

from services.explicit_memory import (
    MAX_NOTE_CHARACTERS,
    MAX_NOTES_PER_IDENTITY,
    ExplicitMemoryCapacityError,
)
from services.natural_memory import MemoryPolicy
from services.semantic_memory import render_evidence
from services.voice_context import VoiceFocus

load_dotenv()


def _load_memory_config() -> dict:
    import yaml

    path = "config/kira.yaml"

    if not os.path.exists(path):
        raise FileNotFoundError(f"Missing required config file: {path}")

    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}

    if "memory" not in cfg:
        raise KeyError("Missing required section: memory")

    memory = cfg["memory"]

    return {
        "db": memory["db"],
        "max_history": int(memory["max_history"]),
        "adaptive_threshold": int(memory["adaptive_threshold"]),
        "policy": MemoryPolicy.from_config(cfg),
    }


_cfg = _load_memory_config()

DB_PATH = _cfg["db"]
MAX_HISTORY = _cfg["max_history"]
ADAPTIVE_THRESHOLD = _cfg["adaptive_threshold"]
MEMORY_POLICY = _cfg["policy"]

_conn: sqlite3.Connection | None = None
_lock = threading.RLock()


@contextmanager
def _database():
    """Serialize transactions on the shared process connection."""
    with _lock:
        if _conn is None:
            raise RuntimeError("Persistent memory has not been initialized")
        with _conn:
            yield _conn


_lang = None


def _get_lang():
    """Returns the LANG instance from config_loader (lazy loading)."""
    global _lang
    if _lang is None:
        try:
            from services.config_loader import LANG as _L

            _lang = _L
        except ImportError:
            _lang = None
    return _lang


# ───------------------------- Initialization -------------------------


def init():
    """Opens (or creates) the SQLite database. Called once at server startup."""
    global _conn
    with _lock:
        if _conn is not None:
            return
        if DB_PATH == ":memory:":
            raise ValueError("Persistent memory requires a file-backed database")
        if MAX_HISTORY < 1:
            raise ValueError("memory.max_history must be positive")
        os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
        descriptor = os.open(DB_PATH, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(descriptor)
            if info.st_uid != os.getuid() or not stat.S_ISREG(info.st_mode):
                raise PermissionError("Memory database must be an owned regular file")
            os.fchmod(descriptor, 0o600)
        finally:
            os.close(descriptor)
        connection = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=5)
        connection.row_factory = sqlite3.Row
        try:
            connection.executescript("""
        CREATE TABLE IF NOT EXISTS facts (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            content   TEXT    NOT NULL,
            source    TEXT    DEFAULT 'user',
            created   TEXT    DEFAULT (datetime('now')),
            updated   TEXT    DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS history (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            satellite_id INTEGER NOT NULL,
            role         TEXT    NOT NULL,
            content      TEXT    NOT NULL,
            created      TEXT    DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS query_stats (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            intent       TEXT    NOT NULL,
            canonical    TEXT    NOT NULL,
            count        INTEGER DEFAULT 1,
            last_seen    TEXT    DEFAULT (datetime('now')),
            extra        TEXT    DEFAULT '{}'
        );

        CREATE INDEX IF NOT EXISTS idx_history_sat ON history(satellite_id, id DESC);
        CREATE INDEX IF NOT EXISTS idx_stats_intent ON query_stats(intent, count DESC);
            """)
            migration = Path(__file__).parent / "migrations/0001_explicit_notes.sql"
            connection.executescript(migration.read_text(encoding="utf-8"))
            connection.executescript((Path(__file__).parent / "migrations/0002_answer_reuse.sql").read_text(encoding="utf-8"))
            if connection.execute("SELECT 1 FROM homecortex_memory_migrations WHERE version=3").fetchone() is None:
                connection.executescript((Path(__file__).parent / "migrations/0003_answer_continuity.sql").read_text(encoding="utf-8"))
            if connection.execute("SELECT 1 FROM homecortex_memory_migrations WHERE version=4").fetchone() is None:
                connection.executescript((Path(__file__).parent / "migrations/0004_shared_memory.sql").read_text(encoding="utf-8"))
            connection.execute("UPDATE explicit_notes SET memory_scope=printf('channel:%lld',satellite_id) WHERE memory_scope IS NULL")
            for channel in MEMORY_POLICY.channels:
                connection.execute("UPDATE explicit_notes SET memory_scope=? WHERE satellite_id=? AND memory_scope=?", ("shared:home", channel, f"channel:{channel}"))
            connection.commit()
        except (sqlite3.Error, OSError, UnicodeError):
            connection.close()
            raise
        _conn = connection
        logging.getLogger(__name__).info("Persistent SQLite memory initialized")


def close():
    """Close the connection without deleting durable state."""
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
            _conn = None


# ──------------------------- Facts (semantic memory) ──-------------------------


def get_facts() -> list[str]:
    """Read shared legacy facts without exposing scoped notes."""
    with _database() as connection:
        rows = connection.execute(
            "SELECT content FROM facts ORDER BY updated DESC, id DESC"
        ).fetchall()
    return [r["content"] for r in rows]


def save_fact(content: str, source: str = "user"):
    """
    Saves a fact.
    If a similar fact already exists (same beginning of the sentence), updates it.
    """
    if not content.strip():
        return

    # Look for an existing fact with the same first 30 chars
    key = content.strip()[:30].lower()
    with _database() as connection:
        existing = connection.execute(
            "SELECT id FROM facts WHERE lower(substr(content,1,30)) = ?", (key,)
        ).fetchone()
        if existing:
            connection.execute(
                "UPDATE facts SET content=?, updated=datetime('now') WHERE id=?",
                (content.strip(), existing["id"]),
            )
        else:
            connection.execute(
                "INSERT INTO facts (content, source) VALUES (?, ?)",
                (content.strip(), source),
            )
    logging.getLogger(__name__).info("Persistent fact saved")


def _explicit_identity(satellite_id: int) -> int:
    if type(satellite_id) is not int or not -(2**63) <= satellite_id < 2**63:
        raise ValueError("Explicit memory identity must be a signed SQLite integer")
    return satellite_id


def _explicit_content(content: str) -> str:
    if not isinstance(content, str) or not content.strip() or len(content.strip()) > MAX_NOTE_CHARACTERS:
        raise ValueError("Explicit memory content must contain between 1 and 500 characters")
    content = content.strip()
    if any(ord(char) < 32 for char in content):
        raise ValueError("Explicit memory content must not contain control characters")
    return content


def _note_scope(identity: int) -> str:
    _explicit_identity(identity)
    return "shared:home" if identity in MEMORY_POLICY.channels else f"channel:{identity}"


def save_explicit_note(satellite_id: int, content: str, *, subject: str = "", source: str = "explicit") -> None:
    scope = _note_scope(satellite_id)
    content = _explicit_content(content)
    if not isinstance(subject, str) or len(subject) > 120 or any(ord(char) < 32 for char in subject) or source not in {"explicit", "conversation"}:
        raise ValueError("Memory provenance is invalid")
    updated = datetime.now(UTC).isoformat(timespec="microseconds")
    capacity = 200 if satellite_id in MEMORY_POLICY.channels else MAX_NOTES_PER_IDENTITY
    with _database() as connection:
        existing = connection.execute(
            "SELECT id FROM explicit_notes WHERE memory_scope=? AND content=? AND subject=?", (scope, content, subject),
        ).fetchone()
        if existing:
            connection.execute("UPDATE explicit_notes SET updated=?,updated_by=? WHERE id=?", (updated, satellite_id, existing["id"]))
            return
        count = connection.execute("SELECT count(*) FROM explicit_notes WHERE memory_scope=?", (scope,)).fetchone()[0]
        if count >= capacity:
            raise ExplicitMemoryCapacityError("Memory capacity reached")
        connection.execute(
            "INSERT INTO explicit_notes(content,satellite_id,updated,memory_scope,subject,source,updated_by) VALUES (?,?,?,?,?,?,?)",
            (content, satellite_id, updated, scope, subject, source, satellite_id),
        )


def list_explicit_notes(satellite_id: int, *, render: bool = True) -> list[str]:
    scope = _note_scope(satellite_id)
    capacity = 200 if satellite_id in MEMORY_POLICY.channels else MAX_NOTES_PER_IDENTITY
    with _database() as connection:
        rows = connection.execute(
            "SELECT content,subject,updated FROM explicit_notes WHERE memory_scope=? ORDER BY updated DESC,id DESC LIMIT ?",
            (scope, capacity),
        ).fetchall()
    return [("[recorded_at=" + row["updated"] + "] " if not render else "") + (row["subject"] + ": " if row["subject"] else "") + (render_evidence(row["content"], getattr(_get_lang(), "_d", {})) if render else row["content"]) for row in rows]


def replace_explicit_note(satellite_id: int, content: str) -> bool:
    scope = _note_scope(satellite_id)
    content = _explicit_content(content)
    with _database() as connection:
        result = connection.execute(
            "UPDATE explicit_notes SET content=?,updated=?,updated_by=? WHERE memory_scope=? AND id="
            "(SELECT id FROM explicit_notes WHERE memory_scope=? ORDER BY updated DESC,id DESC LIMIT 1)",
            (content, datetime.now(UTC).isoformat(timespec="microseconds"), satellite_id, scope, scope),
        )
    return result.rowcount == 1


def forget_explicit_note(satellite_id: int) -> bool:
    scope = _note_scope(satellite_id)
    with _database() as connection:
        result = connection.execute(
            "DELETE FROM explicit_notes WHERE memory_scope=? AND id="
            "(SELECT id FROM explicit_notes WHERE memory_scope=? ORDER BY updated DESC,id DESC LIMIT 1)",
            (scope, scope),
        )
    return result.rowcount == 1


_MEMORY_ROWS = """
    SELECT * FROM (
    SELECT id, 'note' AS kind, content, subject, updated, source, memory_scope
    FROM explicit_notes WHERE memory_scope=:scope
    UNION ALL
    SELECT id, 'fact', content, '', updated, source, 'global' FROM facts
    ) WHERE (:kind IS NULL OR (kind=:kind AND id=:id))
    ORDER BY updated DESC, kind, id DESC LIMIT 41 OFFSET :offset
"""


def _memory_revision(row: sqlite3.Row) -> str:
    return hashlib.sha256(
        json.dumps(tuple(row), ensure_ascii=True).encode()
    ).hexdigest()


def _memory_item(row: sqlite3.Row) -> dict[str, str]:
    content = row["content"]
    if row["kind"] == "fact":
        scope = "automatic" if row["source"] == "auto" else "global"
    else:
        scope = "shared" if row["memory_scope"] == "shared:home" else "personal"
        content = render_evidence(content, getattr(_get_lang(), "_d", {}))
    return {
        "key": f"{row['kind']}-{row['id']}",
        "scope": scope,
        "subject": row["subject"],
        "content": content,
        "revision": _memory_revision(row),
    }


def list_chat_memories(identity: int, offset: int) -> dict:
    scope = _note_scope(identity)
    if type(offset) is not int or not 0 <= offset <= 2**31 - 1:
        raise ValueError("Invalid memory offset")
    with _database() as connection:
        rows = connection.execute(
            _MEMORY_ROWS,
            {"scope": scope, "kind": None, "id": None, "offset": offset},
        ).fetchall()
    return {"items": [_memory_item(row) for row in rows[:40]], "more": len(rows) > 40}


def change_chat_memory(
    identity: int, key: str, revision: str, content: str | None
) -> int:
    scope = _note_scope(identity)
    kind, _, number = key.partition("-")
    if (
        kind not in {"fact", "note"}
        or not number.isdecimal()
        or not 0 < int(number) < 2**63
    ):
        raise ValueError("Invalid memory key")
    item_id = int(number)
    if content is not None:
        content = _explicit_content(content)
        content.encode("utf-8")
    with _database() as connection:
        # The revision check and the write must also exclude external SQLite writers.
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            _MEMORY_ROWS,
            {"scope": scope, "kind": kind, "id": item_id, "offset": 0},
        ).fetchone()
        if not row:
            return 404
        if _memory_revision(row) != revision:
            return 412
        now = datetime.now(UTC).isoformat(timespec="microseconds")
        if kind == "fact":
            if content is None:
                connection.execute("DELETE FROM facts WHERE id=?", (item_id,))
            else:
                connection.execute(
                    "UPDATE facts SET content=?, updated=? WHERE id=?",
                    (content, now, item_id),
                )
            connection.execute("DELETE FROM reusable_answers")
        else:
            if content is None:
                connection.execute(
                    "DELETE FROM explicit_notes WHERE id=? AND memory_scope=?",
                    (item_id, scope),
                )
            else:
                if connection.execute(
                    "SELECT 1 FROM explicit_notes WHERE memory_scope=? AND subject=? AND content=? AND id!=?",
                    (scope, row["subject"], content, item_id),
                ).fetchone():
                    return 409
                connection.execute(
                    "UPDATE explicit_notes SET content=?,updated=?,updated_by=?,source='explicit' WHERE id=? AND memory_scope=?",
                    (content, now, identity, item_id, scope),
                )
            members = (
                MEMORY_POLICY.channels
                if identity in MEMORY_POLICY.channels
                else (identity,)
            )
            connection.executemany(
                "DELETE FROM reusable_answers WHERE satellite_id=?",
                [(member,) for member in members],
            )
    return 204


def delete_fact(fact_id: int):
    """Deletes a fact by its ID."""
    with _database() as connection:
        connection.execute("DELETE FROM facts WHERE id=?", (fact_id,))


def list_facts_with_ids() -> list[dict]:
    """For the admin endpoint /memory/facts."""
    with _database() as connection:
        rows = connection.execute(
            "SELECT id, content, source, created FROM facts ORDER BY updated DESC, id DESC"
        ).fetchall()
    return [dict(r) for r in rows]


# ──------------------------- History (persistent episodic memory) ──-------------------------


def save_exchange(satellite_id: int, user_text: str, reply: str):
    """Saves an exchange in the database. Purges old ones beyond MAX_HISTORY."""
    now = datetime.now().isoformat()
    with _database() as connection:
        connection.execute(
            "INSERT INTO history (satellite_id, role, content, created) VALUES (?,?,?,?)",
            (satellite_id, "user", user_text, now),
        )
        connection.execute(
            "INSERT INTO history (satellite_id, role, content, created) VALUES (?,?,?,?)",
            (satellite_id, "assistant", reply, now),
        )
        # Keep only this satellite's most recent complete exchanges.
        connection.execute(
            """
        DELETE FROM history
        WHERE satellite_id = ?
          AND id NOT IN (
            SELECT id FROM history
            WHERE satellite_id = ?
            ORDER BY id DESC
            LIMIT ?
          )
        """,
            (satellite_id, satellite_id, MAX_HISTORY * 2),
        )


def get_history(satellite_id: int, limit: int = 6) -> list[dict]:
    """Returns the latest exchanges of a satellite in LLM message format."""
    if type(limit) is not int or limit < 0:
        raise ValueError("History limit must be a non-negative integer")
    if limit == 0:
        return []
    with _database() as connection:
        rows = connection.execute(
            "SELECT role, content FROM history WHERE satellite_id=? ORDER BY id DESC LIMIT ?",
            (satellite_id, min(limit, MAX_HISTORY) * 2),
        ).fetchall()
    # Restore chronological order
    return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]


def _answer_key(identity: int, key: str, timestamp: float) -> None:
    _explicit_identity(identity)
    if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key):
        raise ValueError("Answer reuse requires a SHA256 context key")
    if type(timestamp) not in (int, float) or not math.isfinite(timestamp) or timestamp < 0:
        raise ValueError("Answer reuse requires a finite positive timestamp")


def get_reusable_answer(identity: int, key: str, now: float) -> str | None:
    _answer_key(identity, key, now)
    with _database() as connection:
        # Retention removes old rows without changing the latest exchange identity.
        row = connection.execute(
            "SELECT answer FROM reusable_answers WHERE satellite_id=? AND context_key=? AND expires>? "
            "AND history_cursor=(SELECT COALESCE(MAX(id),0) FROM history WHERE satellite_id=?)",
            (identity, key, now, identity),
        ).fetchone()
    return row["answer"] if row else None


def save_reusable_answer(identity: int, key: str, answer: str, expires: float) -> None:
    _answer_key(identity, key, expires)
    if not isinstance(answer, str) or not answer.strip() or len(answer) > 2000:
        raise ValueError("Reusable answer content is invalid")
    with _database() as connection:
        connection.execute(
            "INSERT INTO reusable_answers(satellite_id,context_key,answer,expires,history_cursor) "
            "VALUES (?,?,?,?,(SELECT COALESCE(MAX(id),0) FROM history WHERE satellite_id=?)) "
            "ON CONFLICT(satellite_id,context_key) DO UPDATE SET "
            "answer=excluded.answer,expires=excluded.expires,history_cursor=excluded.history_cursor",
            (identity, key, answer, expires, identity),
        )
        connection.execute(
            "DELETE FROM reusable_answers WHERE satellite_id=? AND context_key NOT IN "
            "(SELECT context_key FROM reusable_answers WHERE satellite_id=? ORDER BY expires DESC,rowid DESC LIMIT 32)",
            (identity, identity),
        )
        connection.execute("DELETE FROM reusable_answers WHERE expires<=?", (expires - 86400,))


def advance_reusable_answer(identity: int, key: str) -> None:
    _answer_key(identity, key, 0)
    with _database() as connection:
        connection.execute(
            "UPDATE reusable_answers SET history_cursor=(SELECT COALESCE(MAX(id),0) FROM history WHERE satellite_id=?) "
            "WHERE satellite_id=? AND context_key=?",
            (identity, identity, key),
        )


def clear_history(satellite_id: int):
    """Delete only the explicitly selected conversation."""
    with _database() as connection:
        connection.execute("DELETE FROM history WHERE satellite_id=?", (satellite_id,))
        connection.execute("DELETE FROM reusable_answers WHERE satellite_id=?", (satellite_id,))


# ──------------------------- Stats and automatic adaptation ──-------------------------

# Learning thresholds
LEARN_THRESHOLD_CITY = 5  # number of times a city is requested → default city
LEARN_THRESHOLD_HABIT = 10  # number of times an action is repeated → habit noted
LEARN_THRESHOLD_SUGGEST = 20  # number of times → proactive suggestion in the prompt


def _get_intent_patterns() -> dict:
    """Returns intent patterns from LANG config. Empty dict if unavailable."""
    lang = _get_lang()
    if lang and hasattr(lang, "_d"):
        patterns = lang._d.get("intent_patterns")
        if patterns:
            return patterns
    return {}


def _get_stop_words() -> list[str]:
    """Returns stop words for canonical extraction from LANG config."""
    lang = _get_lang()
    if lang and hasattr(lang, "_d"):
        words = lang._d.get("intent_stop_words")
        if words:
            return words
    return []


def detect_intent(text: str) -> tuple[str, str]:
    """
    Detects the main intent of a query.
    Returns (intent, canonical) where canonical is the normalized form.
    e.g.: "Quelle est la météo à Genève ?" → ("météo", "météo genève")
    """
    import re

    lower = text.lower().strip()
    clean = re.sub(r"[?!.,;:]", "", lower).strip()
    stop_words = _get_stop_words()

    for intent, keywords in _get_intent_patterns().items():
        if any(kw in clean for kw in keywords):
            words = [w for w in clean.split() if len(w) > 3 and w not in stop_words]
            canonical = intent + " " + " ".join(words[:3])
            return intent, canonical.strip()

    return "other", clean[:40]


def track_query(text: str, extra: dict | None = None):
    """
    Records a query in query_stats.
    Increments the counter if the canonical already exists.
    Called from server.py on each request.
    """
    if not text.strip():
        return
    import json

    intent, canonical = detect_intent(text)
    extra_json = json.dumps(extra or {}, ensure_ascii=False)

    with _database() as connection:
        existing = connection.execute(
            "SELECT id, count FROM query_stats WHERE canonical = ?", (canonical,)
        ).fetchone()
        if existing:
            connection.execute(
                "UPDATE query_stats SET count = count + 1, "
                "last_seen = datetime('now'), extra = ? WHERE id = ?",
                (extra_json, existing["id"]),
            )
        else:
            connection.execute(
                "INSERT INTO query_stats (intent, canonical, count, extra) VALUES (?,?,1,?)",
                (intent, canonical, extra_json),
            )


def get_stats(limit: int = 20) -> list[dict]:
    """Returns the most frequent queries — for the admin endpoint."""
    if type(limit) is not int or limit < 0:
        raise ValueError("Statistics limit must be a non-negative integer")
    with _database() as connection:
        rows = connection.execute(
            "SELECT intent, canonical, count, last_seen FROM query_stats "
            "ORDER BY count DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def build_adaptive_context() -> str:
    """
    Analyzes stats and generates an adaptive context block
    injected into the system prompt.
    All text comes from LANG config (multilingual).
    Returns empty string if LANG not available.
    """
    lang = _get_lang()
    if not lang or not hasattr(lang, "_d"):
        return ""

    with _database() as connection:
        rows = connection.execute(
            "SELECT intent, canonical, count FROM query_stats "
            "WHERE count >= ? ORDER BY count DESC LIMIT 10",
            (LEARN_THRESHOLD_HABIT,),
        ).fetchall()

    if not rows:
        return ""

    # Keys for weather/light/question intents — from LANG config
    weather_key = lang._d.get("intent_weather_key", "")
    light_key = lang._d.get("intent_light_key", "")
    question_key = lang._d.get("intent_question_key", "")

    # Message templates — from LANG config
    tpl_weather = lang._d.get("memory_habit_weather", "")
    tpl_action = lang._d.get("memory_habit_action", "")
    tpl_question = lang._d.get("memory_habit_question", "")
    header = lang._d.get("memory_habits_header", "")

    if not header:
        return ""

    lines = []
    for row in rows:
        intent = row["intent"]
        canonical = row["canonical"]
        count = row["count"]

        if (
            weather_key
            and intent == weather_key
            and count >= LEARN_THRESHOLD_CITY
            and tpl_weather
        ):
            words = canonical.replace(weather_key, "").strip().split()
            if words:
                lines.append(
                    tpl_weather.format(city=words[0].capitalize(), count=count)
                )

        elif (
            light_key
            and intent == light_key
            and count >= LEARN_THRESHOLD_HABIT
            and tpl_action
        ):
            lines.append(tpl_action.format(canonical=canonical, count=count))

        elif (
            question_key
            and intent == question_key
            and count >= LEARN_THRESHOLD_HABIT
            and tpl_question
        ):
            lines.append(tpl_question.format(canonical=canonical, count=count))

    if not lines:
        return ""

    return "\n" + header + "\n" + "\n".join(lines) + "\n"


def build_memory_context(satellite_id: int | None = None, *, focus: VoiceFocus | None = None) -> str:
    return _build_memory_context(satellite_id, include_adaptive=True, focus=focus)


def build_factual_memory_context(satellite_id: int) -> str:
    return _build_memory_context(satellite_id, include_adaptive=False)


def _build_memory_context(
    satellite_id: int | None, *, include_adaptive: bool, focus: VoiceFocus | None = None
) -> str:
    """Use the authorized notebook and exclude unverified model assertions."""
    lang = _get_lang()
    parts = []

    with _database() as connection:
        rows = connection.execute(
            "SELECT content FROM facts WHERE source IS NULL OR "
            "source != 'auto' ORDER BY updated DESC, id DESC"
        ).fetchall()
    facts = [row["content"] for row in rows]
    if satellite_id is not None:
        notes = list_explicit_notes(satellite_id, render=False)
        if focus is None:
            notes = notes[:20 if satellite_id in MEMORY_POLICY.channels else 5]
        facts = notes + facts
    if focus is not None:
        facts = focus.facts(facts)
    if facts and lang and hasattr(lang, "_d"):
        header = lang._d.get("memory_facts_header", "")
        if header:
            lines = "\n".join(f"- {f}" for f in facts[:25 if satellite_id in MEMORY_POLICY.channels else 15])
            parts.append(f"{header}\n{lines}")

    adaptive = build_adaptive_context() if include_adaptive and focus is None else ""
    if adaptive.strip():
        parts.append(adaptive.strip())

    if not parts:
        return ""
    return "\n" + "\n\n".join(parts) + "\n"


# ──------------------------- Automatic fact extraction from exchanges -------------------------


def _get_fact_triggers() -> list[str]:
    """Returns fact triggers from LANG config. Empty list if unavailable."""
    lang = _get_lang()
    if lang and hasattr(lang, "_d"):
        triggers = lang._d.get("fact_triggers")
        if triggers:
            return triggers
    return []


def maybe_extract_fact(user_text: str) -> bool:
    """Retain legacy trigger detection without authorizing a persistent write."""
    lower = user_text.lower()
    return any(trigger in lower for trigger in _get_fact_triggers())
