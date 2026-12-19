# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT


import asyncio
import logging
import sqlite3
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import suppress

from starlette.exceptions import HTTPException
from starlette.responses import StreamingResponse

from services.chat_stream import ChatCancelled, ChatStream

PCM_TYPE = "application/vnd.kira.pcm16"
Emitter = Callable[[bytes], None]


def speech_frames(
    operation: Callable[[Emitter], Awaitable[None]],
) -> AsyncGenerator[bytes]:
    queue = ChatStream()

    def emit(pcm: bytes) -> None:
        queue.emit({"audio": len(pcm).to_bytes(4, "big") + pcm})

    async def produce() -> None:
        try:
            await operation(emit)
            await asyncio.to_thread(emit, b"")
        except ChatCancelled:
            return
        except (
            OSError,
            EOFError,
            HTTPException,
            RuntimeError,
            ValueError,
            sqlite3.Error,
        ) as error:
            logging.getLogger(__name__).warning(
                "Speech stream interrupted", extra={"error_type": type(error).__name__}
            )

    async def frames() -> AsyncGenerator[bytes]:
        task = asyncio.create_task(produce())
        try:
            while True:
                event = await asyncio.to_thread(queue.receive)
                if event is not None:
                    block = event["audio"]
                    yield block
                    if len(block) == 4:
                        return
                elif task.done() and queue.events.empty():
                    return
        finally:
            queue.cancelled.set()
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    return frames()


def speech_response(
    operation: Callable[[Emitter], Awaitable[None]],
) -> StreamingResponse:
    return StreamingResponse(
        speech_frames(operation),
        media_type=PCM_TYPE,
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
            "X-Content-Type-Options": "nosniff",
        },
    )
