# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Reject configured nonconversational transcriptions at the voice boundary."""

from collections.abc import Mapping

from services.quick_replies import normalize


class VoiceInputFilter:
    def __init__(self, resources: Mapping) -> None:
        settings = resources.get("voice_input_filter", {})
        if not isinstance(settings, Mapping):
            raise TypeError("Voice input filter resources must be a mapping")
        phrases = settings.get("ignored_transcriptions", [])
        if (
            not isinstance(phrases, list)
            or len(phrases) > 32
            or any(
                not isinstance(phrase, str)
                or len(phrase) > 160
                or not normalize(phrase)
                for phrase in phrases
            )
        ):
            raise ValueError("Ignored transcriptions must be bounded nonempty phrases")
        self._phrases = frozenset(normalize(phrase) for phrase in phrases)

    def ignores(self, text: str) -> bool:
        return normalize(text) in self._phrases
