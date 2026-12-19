# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

_BOUNDARY = re.compile(r"(?<=[.!?…])\s+|\n+")
_WORD = re.compile(r"[^\W_]+")


def _fold(value: str) -> str:
    return "".join(
        char
        for char in unicodedata.normalize("NFD", value.casefold())
        if not unicodedata.combining(char)
    )


def _tokens(text: str) -> set[str]:
    return set(_WORD.findall(_fold(text)))


def general_topic(
    question: str,
    resources: Mapping[str, Any],
    names: Iterable[str],
    personal_markers: Iterable[str],
) -> bool:
    """Limit the extraction shortcut to a single impersonal voice request."""
    if not resources.get("voice_focus") or len(question) > 240:
        return False
    if re.search(r"[.!?…]", question.rstrip(" .!?…")):
        return False
    focus = VoiceFocus(question, [], resources)
    if focus.personal or focus.complete:
        return False
    words = _WORD.findall(_fold(question))
    if any(_tokens(name).intersection(words) for name in names):
        return False
    # A pronoun in the opening request need not describe the speaker.
    for prefix in sorted(resources["voice_direct_prefixes"], key=len, reverse=True):
        opening = _WORD.findall(_fold(prefix))
        if words[: len(opening)] == opening:
            topic = set(words[len(opening) :])
            return bool(topic) and not topic.intersection(map(_fold, personal_markers))
    return False


class VoiceFocus:
    """Select from authorized data for one turn without retaining a second memory."""

    def __init__(
        self, question: str, history: list[dict[str, str]], resources: Mapping[str, Any]
    ) -> None:
        self.rules = resources["voice_focus"]
        words = _tokens(question)
        normalized = " " + " ".join(_WORD.findall(_fold(question))) + " "
        self.personal = bool(words.intersection(self.rules["personal"])) or any(
            f" {phrase} " in normalized for phrase in self.rules["identity"]
        )
        self.complete = bool(words.intersection(self.rules["verbatim"]))
        self.terms = words.difference(self.rules["ignore"])
        if not self.terms or words.intersection(self.rules["followup"]):
            for row in history[-2:]:
                self.terms.update(
                    _tokens(row["content"][-1200:]).difference(self.rules["ignore"])
                )

    def score(self, text: str) -> int:
        return len(self.terms.intersection(_tokens(text)))

    def facts(self, authorized: list[str]) -> list[str]:
        # Keep original chronology for conflicting evidence and preserve whole records.
        scores = [self.score(value) for value in authorized]
        matches = [i for i, score in enumerate(scores) if score]
        best = sorted(matches, key=scores.__getitem__, reverse=True)[:6]
        if self.personal and not best:
            best.extend(range(min(3, len(authorized))))
        return [authorized[i] for i in sorted(set(best))]

    def _excerpt(self, text: str, limit: int) -> str:
        if len(text) <= limit:
            return text
        sentences = [s for s in _BOUNDARY.split(text) if s.strip()]
        if not sentences:
            return "…"
        best = max(sentences, key=self.score)
        if len(best) > limit:
            match = next(
                (m for m in _WORD.finditer(best) if _fold(m.group()) in self.terms),
                None,
            )
            start = max(0, match.start() - limit // 3) if match else 0
            best = best[start : start + limit]
        return "… " + best.strip() + " …"

    def history(self, rows: list[dict[str, str]]) -> list[dict[str, str]]:
        if self.complete or sum(len(row["content"]) for row in rows) <= 3200:
            return rows
        return [
            {
                **row,
                "content": self._excerpt(
                    row["content"], 1200 if i >= len(rows) - 4 else 180
                ),
            }
            for i, row in enumerate(rows)
        ]
