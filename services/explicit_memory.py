# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Recognize explicit memory requests without interpreting their stored content."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from string import Formatter
from typing import Literal

MAX_NOTE_CHARACTERS = 500
MAX_NOTES_PER_IDENTITY = 20


class ExplicitMemoryCapacityError(ValueError):
    pass


@dataclass(frozen=True)
class MemoryCommand:
    operation: Literal["remember", "recall", "replace", "forget", "invalid"]
    content: str = ""


class MemoryCommands:
    def __init__(self, resources: Mapping[str, object], names: Sequence[str] = ()):
        if not isinstance(resources, Mapping):
            raise TypeError("Memory resources must be a mapping")
        data = resources.get("explicit_memory", {})
        if not isinstance(data, Mapping):
            raise TypeError("Explicit memory resources must be a mapping")
        self.phrases: dict[str, tuple[str, ...]] = {}
        self.replies: dict[str, str] = {}
        if isinstance(names, str) or any(not isinstance(name, str) or not name.strip() for name in names):
            raise ValueError("Assistant names must be nonempty strings")
        self.names = tuple(sorted(names, key=len, reverse=True))
        for key in ("remember", "replace", "recall", "forget"):
            values = data.get(key, [])
            if not isinstance(values, list) or any(
                not isinstance(value, str) or not value.strip() for value in values
            ):
                raise ValueError("Explicit memory phrases must be nonempty strings")
            self.phrases[key] = tuple(values)
        if data:
            for key in ("saved", "replaced", "forgotten", "empty", "invalid", "full", "failed", "recalled"):
                value = data.get(key)
                if not isinstance(value, str) or not value.strip():
                    raise ValueError("Explicit memory replies must be nonempty strings")
                parsed = list(Formatter().parse(value))
                if any(spec or conversion for _, _, spec, conversion in parsed):
                    raise ValueError("Explicit memory reply formatting is invalid")
                fields = [field for _, field, _, _ in parsed if field is not None]
                if fields != (["items"] if key == "recalled" else []):
                    raise ValueError("Explicit memory reply interpolation is invalid")
                self.replies[key] = value

    def parse(self, text: str) -> MemoryCommand | None:
        text = text.strip()
        for name in self.names:
            match = re.match(re.escape(name) + r"(?=[\s,:])\s*[, :]\s*", text, re.IGNORECASE)
            if match:
                text = text[match.end():]
                break
        matching_text = text.replace("\u2019", "'")
        normalized = matching_text.rstrip(".?! ").casefold()
        exact_operations: tuple[Literal["recall", "forget"], ...] = ("recall", "forget")
        for exact_operation in exact_operations:
            if normalized in {value.casefold() for value in self.phrases[exact_operation]}:
                return MemoryCommand(exact_operation)
        prefix_operations: tuple[Literal["replace", "remember"], ...] = ("replace", "remember")
        for prefix_operation in prefix_operations:
            prefixes = sorted(self.phrases[prefix_operation], key=len, reverse=True)
            for prefix in prefixes:
                match = re.match(re.escape(prefix) + r"(?=\s|:|$)[\s:]*", matching_text, re.IGNORECASE)
                if match:
                    content = text[match.end():].strip()
                    if not content or len(content) > MAX_NOTE_CHARACTERS or any(ord(c) < 32 for c in content):
                        return MemoryCommand("invalid")
                    return MemoryCommand(prefix_operation, content)
        return None

    def reply(self, key: str, **values: str) -> str:
        return self.replies[key].format(**values)
