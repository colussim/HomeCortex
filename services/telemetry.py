# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""
services/telemetry.py — per-request timing traces.

Every voice (/transcribe) and text (/chat) request produces one trace:
  {time, room, heard, reply, route, category, ha_ack, ms: {stt, llm, ha, tool}, total_ms}

Stage timings are accumulated through a context variable, so the backends only
need `with telemetry.stage("llm"): ...` — no plumbing through function signatures.
Traces are kept in SQLite (data/traces.db, 30 days) and exposed by GET /traces.
"""

import contextvars
import functools
import os
import sqlite3
import threading
import time
from contextlib import contextmanager

from services.diagnostics import report_failure

DB_PATH = os.getenv("HOMECORTEX_TRACES_DB", "data/traces.db")
RETENTION_DAYS = 30
STAGES = ("stt", "llm", "ha", "tool")

_current: contextvars.ContextVar = contextvars.ContextVar("hc_trace", default=None)
_lock = threading.Lock()
_conn: sqlite3.Connection | None = None


def init() -> None:
    global _conn
    with _lock:
        if _conn is not None:
            return
        os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        _conn.execute("""
            CREATE TABLE IF NOT EXISTS traces (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL, kind TEXT, room TEXT, heard TEXT, reply TEXT,
                route TEXT, category TEXT, ha_ack TEXT,
                stt_ms INTEGER, llm_ms INTEGER, ha_ms INTEGER, tool_ms INTEGER,
                total_ms INTEGER)
        """)
        _conn.execute("CREATE INDEX IF NOT EXISTS idx_traces_ts ON traces(ts)")
        _conn.execute("DELETE FROM traces WHERE ts < ?", (time.time() - RETENTION_DAYS * 86400,))
        _conn.commit()


def close() -> None:
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
            _conn = None


@contextmanager
def stage(name: str):
    """Add the elapsed time of the block to the current trace (no-op outside a trace)."""
    trace = _current.get()
    t0 = time.perf_counter()
    try:
        yield
    finally:
        if trace is not None:
            trace[name] = trace.get(name, 0) + int((time.perf_counter() - t0) * 1000)


def timed(name: str):
    """Decorator version of stage() for synchronous functions."""
    def wrap(fn):
        @functools.wraps(fn)
        def inner(*args, **kwargs):
            with stage(name):
                return fn(*args, **kwargs)
        return inner
    return wrap


def _route(ms: dict, result: dict) -> str:
    if ms.get("llm"):
        return "LLM"
    if ms.get("tool"):
        return "outil"
    if ms.get("ha") or result.get("category") == "HA":
        return "HA"
    return "bypass"


def traced(kind: str):
    """Decorator for async endpoints returning a result dict with 'heard'/'reply'."""
    def wrap(fn):
        @functools.wraps(fn)
        async def inner(*args, **kwargs):
            trace: dict = {}
            token = _current.set(trace)
            t0 = time.perf_counter()
            try:
                result = await fn(*args, **kwargs)
            finally:
                _current.reset(token)
            try:
                if isinstance(result, dict) and result.get("heard"):
                    record(kind, result, trace, int((time.perf_counter() - t0) * 1000))
            except (sqlite3.Error, OSError, ValueError, TypeError, OverflowError) as exc:
                report_failure("Optional telemetry write failed", exc)
            return result
        return inner
    return wrap


def record(kind: str, result: dict, ms: dict, total_ms: int) -> None:
    if _conn is None:
        return
    with _lock:
        _conn.execute(
            "INSERT INTO traces (ts, kind, room, heard, reply, route, category, ha_ack,"
            " stt_ms, llm_ms, ha_ms, tool_ms, total_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (time.time(), kind, result.get("room", ""), result.get("heard", ""),
             result.get("reply", ""), _route(ms, result), result.get("category", ""),
             result.get("ha_ack", ""), ms.get("stt", 0), ms.get("llm", 0),
             ms.get("ha", 0), ms.get("tool", 0), total_ms))
        _conn.commit()


def recent(limit: int = 50, room: str | None = None) -> list[dict]:
    if _conn is None:
        return []
    limit = max(1, min(int(limit), 500))
    sql = ("SELECT id, ts, kind, room, heard, reply, route, category, ha_ack,"
           " stt_ms, llm_ms, ha_ms, tool_ms, total_ms FROM traces")
    args: list = []
    if room:
        sql += " WHERE room = ?"
        args.append(room)
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    with _lock:
        rows = _conn.execute(sql, args).fetchall()
    return [{
        "id": r[0], "time": r[1], "kind": r[2], "room": r[3], "heard": r[4], "reply": r[5],
        "route": r[6], "category": r[7], "ha_ack": r[8],
        "ms": {"stt": r[9], "llm": r[10], "ha": r[11], "tool": r[12]}, "total_ms": r[13],
    } for r in rows]


def stats(hours: int = 24) -> dict:
    if _conn is None:
        return {"count": 0}
    since = time.time() - max(1, int(hours)) * 3600
    with _lock:
        totals = [r[0] for r in _conn.execute(
            "SELECT total_ms FROM traces WHERE ts >= ? ORDER BY total_ms", (since,))]
        no_llm = _conn.execute(
            "SELECT COUNT(*) FROM traces WHERE ts >= ? AND llm_ms = 0", (since,)).fetchone()[0]
    n = len(totals)
    if n == 0:
        return {"count": 0, "hours": hours}
    pct = lambda p: totals[min(n - 1, int(p * n))]
    return {"count": n, "hours": hours, "p50_ms": pct(0.50), "p95_ms": pct(0.95),
            "without_llm_ratio": round(no_llm / n, 2)}
