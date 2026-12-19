# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Validate a bounded transcript and a single new submission."""

import base64
import json
import re
import struct

from fastapi import HTTPException, Request

from services.thread_context import ThreadContext


def valid_preview(audio: bytes) -> bool:
    size = len(audio)
    if not 6444 <= size <= 960044 or size % 2:
        return False
    return audio[:44] == struct.pack(
        "<4sI8sIHHIIHH4sI",
        b"RIFF",
        size - 8,
        b"WAVEfmt ",
        16,
        1,
        1,
        16000,
        32000,
        2,
        16,
        b"data",
        size - 44,
    )


def _text(value: object, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError("Invalid thread text")
    value.encode("utf-8")
    return value


def _context(body: dict) -> ThreadContext:
    name = _text(body["conversation"], 36)
    if not re.fullmatch(
        r"legacy|[a-f0-9]{8}-(?:[a-f0-9]{4}-)4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}",
        name,
    ):
        raise ValueError("Invalid thread identifier")
    turns = body["history"]
    if not isinstance(turns, list) or len(turns) > 10:
        raise ValueError("Invalid thread size")
    messages: list[dict[str, str]] = []
    for turn in turns:
        if not isinstance(turn, dict) or turn.keys() != {"text", "reply"}:
            raise ValueError("Invalid thread turn")
        messages.extend(
            (
                {"role": "user", "content": _text(turn["text"], 8000)},
                {"role": "assistant", "content": _text(turn["reply"], 65536)},
            )
        )
    if sum(len(item["content"].encode()) for item in messages) > 65536:
        raise ValueError("Thread exceeds its bound")
    return ThreadContext(name, messages)


async def read_thread(
    request: Request, voice: bool
) -> tuple[ThreadContext, str | bytes]:
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > (2 << 20 if voice else 512 << 10):
            raise HTTPException(
                status_code=413, detail="Thread request exceeds its bound"
            )
        payload.extend(chunk)
    try:
        body = json.loads(payload)
        if not isinstance(body, dict) or body.keys() != {
            "conversation",
            "history",
            "audio" if voice else "text",
        }:
            raise ValueError("Invalid thread request")
        thread = _context(body)
        if not voice:
            return thread, _text(body["text"], 8000).strip()
        audio = base64.b64decode(body["audio"], validate=True)
        if (
            not 6444 <= len(audio) <= 960044
            or audio[:4] != b"RIFF"
            or audio[8:12] != b"WAVE"
        ):
            raise ValueError("Invalid thread audio")
        return thread, audio
    except (ValueError, KeyError, TypeError, RecursionError) as error:
        raise HTTPException(status_code=400, detail="Invalid thread request") from error
