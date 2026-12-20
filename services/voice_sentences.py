# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT


import queue
import re
import time
from collections.abc import Iterable, Mapping
from typing import Any

from services.chat_stream import ChatStream

_BOUNDARY = re.compile(r"""[.!?…]+[»”"')]*\s+""")
_ABBREVIATION = re.compile(
    r"(?:\b(?:[A-Za-zÀ-ÿ]|dr|mr|mrs|ms|mme|mlle|prof|st|etc|ex|e\.g|i\.e)|^\d+)\.$",
    re.IGNORECASE,
)


def _words(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def direct_answer(
    question: str, resources: Mapping[str, Any], devices: Iterable[str]
) -> bool:
    normalized = _words(question) + " "
    if not any(
        normalized.startswith(prefix + " ")
        for prefix in resources.get("voice_direct_prefixes", ())
    ):
        return False
    terms = [*resources["voice_live_terms"], *resources["ha_action_verbs"], *devices]
    return not any(
        " " + _words(term) + " " in " " + normalized for term in terms if term
    )


class VoiceSentences(ChatStream):
    """Only an answer generation without tools can commit speech."""

    def __init__(self) -> None:
        super().__init__()
        self.enabled = False
        self.direct = False
        self.personalized = False
        self.text = ""
        self.offset = 0
        self.count = 0
        self.started = time.monotonic()
        self.timing: dict[str, int] = {}
        self._deferred: dict[str, Any] | None = None

    def mark(self, name: str) -> None:
        self.timing.setdefault(name, round((time.monotonic() - self.started) * 1000))

    def next_audio(self, continuation: bool) -> dict[str, Any] | None:
        item, self._deferred = self._deferred, None
        if item is None:
            item = self.receive()
        if not continuation or not item or "sentence" not in item:
            return item
        # Keep the opening immediate. Pack only queued continuations within one codec segment.
        text = item["sentence"]
        while len(text) < 220:
            try:
                following = self.events.get_nowait()
            except queue.Empty:
                break
            if (
                "sentence" not in following
                or len(text) + 1 + len(following["sentence"]) > 220
            ):
                self._deferred = following
                break
            text += " " + following["sentence"]
        return {"sentence": text}

    def emit(self, event: dict[str, Any]) -> None:
        self.check()
        if event["type"] != "delta" or not self.enabled or self.personalized:
            return
        if not self.text:
            self.mark("first_token_ms")
        if self.count >= 12 or len(self.text) >= 8000:
            return
        self.text += event["text"]
        if len(self.text) > 8000:
            return
        for match in _BOUNDARY.finditer(self.text, self.offset):
            part = self.text[self.offset : match.end()].strip()
            if _ABBREVIATION.search(part) or len(part) < 8:
                continue
            if any(token in part for token in ("[", "]", "://", "<", "~~~", "`")):
                return
            self.offset = match.end()
            self.count += 1
            super().emit({"sentence": part})
            if self.count >= 12:
                return

    def finish(self, result: dict[str, Any], spoken: str) -> None:
        if self.offset:
            prefix = self.text[: self.offset].strip()
            if not spoken.startswith(prefix) or len(spoken) > 8000:
                super().emit({"result": result, "interrupted": True})
                return
            remaining = spoken[len(prefix) :].strip()
            if remaining:
                super().emit({"sentence": remaining})
        elif (
            self.direct
            and self.enabled
            and not self.personalized
            and result.get("status") == "success"
            and 0 < len(spoken) <= 8000
            and spoken.strip()
        ):
            # A single sentence can finish without a following whitespace token.
            super().emit({"sentence": spoken})
        super().emit({"result": result})
