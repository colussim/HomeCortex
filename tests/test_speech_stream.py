# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT


import asyncio
import socket
import sys
import unittest
from unittest.mock import patch

from backends import voxtral as v
from transport.speech_response import speech_response


class ResponseTests(unittest.IsolatedAsyncioTestCase):
    async def test_first_block_before_completion(self):
        resume = asyncio.Event()

        async def generate(emit):
            emit(b"ab")
            await resume.wait()
            emit(b"cd")

        response = speech_response(generate)
        self.assertEqual(response.headers["cache-control"], "no-store")
        stream = response.body_iterator
        self.assertEqual(await asyncio.wait_for(anext(stream), 2), b"\0\0\0\2ab")
        resume.set()
        self.assertEqual([x async for x in stream], [b"\0\0\0\2cd", bytes(4)])

    async def test_interrupted_stream_is_not_complete(self):
        async def generate(emit):
            emit(b"ab")
            raise OSError("Unavailable")

        with self.assertLogs("transport.speech_response", level="WARNING"):
            self.assertEqual(
                [x async for x in speech_response(generate).body_iterator],
                [b"\0\0\0\2ab"],
            )

    async def test_cancel(self):
        cancelled = asyncio.Event()

        async def generate(emit):
            try:
                emit(b"ab")
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        stream = speech_response(generate).body_iterator
        await anext(stream)
        await stream.aclose()
        self.assertTrue(cancelled.is_set())


class StreamingTests(unittest.TestCase):
    def test_forward_and_reset(self):
        backend = v.VoxtralBackend()
        self.addCleanup(backend.close)
        output = []
        pcm = b"ab" * 4096
        with (
            patch.object(backend, "_connect"),
            patch.object(backend, "_stop") as stop,
            patch.object(v, "_send") as send,
            patch.object(v, "_receive") as receive,
        ):
            receive.side_effect = [pcm, pcm, b"\0"]
            backend.stream("Sample", "morning", output.append)
            self.assertEqual(output, [pcm, pcm])
            self.assertEqual(send.call_args.args[1], b"\xffmorning\0Sample")
            stop.assert_not_called()
            for error, frames in [
                (ValueError, [b"\0"]),
                (ValueError, [b"abc"]),
                (EOFError, [pcm, EOFError()]),
            ]:
                receive.side_effect = frames
                with self.assertRaises(error):
                    backend.stream("Sample", "day", output.append)
            self.assertEqual(stop.call_count, 3)
            with self.assertRaises(ValueError):
                backend.stream("", "day", output.append)

    def test_continuous_filter(self):
        reader, writer = socket.socketpair()
        with (
            reader,
            writer,
            patch.object(
                v,
                "_command",
                return_value=[
                    sys.executable,
                    "-I",
                    "-c",
                    "import sys\nsys.stdout.buffer.write(sys.stdin.buffer.read())",
                ],
            ),
        ):
            reader.settimeout(2)
            v._filtered(writer, "day", iter([b"ab", b"cd"]))
            self.assertEqual(v._receive(reader, 8), b"abcd")
            self.assertEqual(v._receive(reader, 8), b"\0")
