# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import asyncio
import json
import logging
import sqlite3
import time
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import suppress
from typing import Any

from httpx import HTTPError
from ollama import ResponseError
from starlette.exceptions import HTTPException
from starlette.responses import StreamingResponse

from services.chat_stream import ChatCancelled, ChatStream, streaming_chat


def chat_response(operation: Callable[[], Coroutine[Any, Any, dict[str, Any]]]) -> StreamingResponse:
    stream = ChatStream()

    async def produce() -> None:
        try:
            with streaming_chat(stream):
                result = await operation()
            await asyncio.to_thread(stream.emit, {"type": "done", "result": result})
        except ChatCancelled:
            return
        except (HTTPException, HTTPError, ResponseError, OSError, RuntimeError, ValueError, TypeError, KeyError, sqlite3.Error) as error:
            logging.getLogger(__name__).warning(
                "Chat stream failed", extra={"error_type": type(error).__name__}
            )
            if not stream.cancelled.is_set():
                await asyncio.to_thread(stream.emit, {"type": "error", "code": "processing_failed"})

    async def events() -> AsyncIterator[bytes]:
        producer = asyncio.create_task(produce())
        heartbeat = time.monotonic()
        try:
            yield b'{"type":"status","phase":"thinking"}\n'
            while True:
                event = await asyncio.to_thread(stream.receive)
                if event is not None:
                    yield (json.dumps(event, ensure_ascii=False) + "\n").encode()
                    if event["type"] in {"done", "error"}:
                        break
                elif time.monotonic() - heartbeat >= 5:
                    yield b"\n"
                    heartbeat = time.monotonic()
        finally:
            stream.cancelled.set()
            producer.cancel()
            with suppress(asyncio.CancelledError):
                await producer

    return StreamingResponse(events(), media_type="application/x-ndjson", headers={
        "Cache-Control": "no-store", "X-Accel-Buffering": "no",
        "X-Content-Type-Options": "nosniff",
    })
