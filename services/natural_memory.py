# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Capture bounded user assertions while keeping identity separate from access."""

import re
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from services.quick_replies import normalize
from services.thread_context import Scope, owner


@dataclass(frozen=True)
class MemoryPolicy:
    channels: tuple[int, ...] = ()
    enabled: bool = False
    default_person: str = ""
    semantic: bool = False

    @classmethod
    def from_config(cls, data: Mapping) -> MemoryPolicy:
        memory = data.get("memory", {})
        if not isinstance(memory, Mapping):
            raise TypeError("Memory configuration must be a mapping")
        natural = memory.get("natural", {})
        if not isinstance(natural, Mapping):
            raise TypeError("Natural memory configuration must be a mapping")
        channels = natural.get("shared_channels", [])
        enabled = natural.get("enabled", False)
        person = natural.get("default_person", "")
        semantic = natural.get("semantic", False)
        if (
            not isinstance(channels, list)
            or len(channels) > 16
            or any(
                type(item) is not int or not -(2**63) <= item < 2**63
                for item in channels
            )
            or len(set(channels)) != len(channels)
        ):
            raise ValueError(
                "Shared memory channels must be distinct SQLite identities"
            )
        if (
            type(enabled) is not bool
            or not isinstance(person, str)
            or len(person) > 120
            or any(ord(char) < 32 for char in person)
        ):
            raise ValueError("Natural memory settings are invalid")
        if type(semantic) is not bool or (semantic and not enabled):
            raise ValueError("Semantic memory requires enabled natural learning")
        if enabled and not channels:
            raise ValueError("Natural memory requires explicit shared channels")
        return cls(tuple(channels), enabled, person.strip(), semantic)


def person_names(people: Sequence[Mapping]) -> dict[str, str]:
    names: dict[str, str] = {}
    for person in people:
        aliases = person.get("aliases", [])
        if (
            not isinstance(aliases, list)
            or not aliases
            or any(not isinstance(alias, str) for alias in aliases)
        ):
            continue
        label = person.get("canonical_name") or aliases[0]
        if (
            not isinstance(label, str)
            or not label.strip()
            or len(label) > 120
            or any(ord(char) < 32 for char in label)
        ):
            continue
        for alias in aliases:
            key = normalize(alias)
            if key:
                names[key] = label if key not in names or names[key] == label else ""
    return {key: label for key, label in names.items() if label}


@dataclass(frozen=True)
class Assertion:
    content: str
    subject: str


class NaturalMemory:
    def __init__(self) -> None:
        self._pending: dict[Scope, tuple[float, str]] = {}
        self._subjects: dict[Scope, tuple[float, str]] = {}
        self._lock = threading.Lock()

    def discard_pending(self, identity: int) -> None:
        with self._lock:
            self._pending = {key: value for key, value in self._pending.items() if owner(key) != identity}

    def subject(self, identity: Scope, fallback: str = "") -> str:
        with self._lock:
            recent = self._subjects.get(identity)
            return fallback or (recent[1] if recent and time.monotonic() - recent[0] < 900 else "")

    def defer(self, identity: Scope, content: str) -> bool:
        with self._lock:
            if identity in self._pending or len(self._pending) < 64:
                self._pending[identity] = (time.monotonic(), content)
                return True
            return False

    def observe(
        self,
        text: str,
        identity: Scope,
        subject: str,
        resources: Mapping,
        names: Mapping[str, str],
        *,
        capture: bool = True,
    ) -> Assertion | str | None:
        if not 0 < len(text) <= 1000 or any(ord(char) < 32 for char in text):
            return None
        policy = resources.get("natural_memory", {})
        if not isinstance(policy, Mapping):
            raise TypeError("Natural memory resources must be a mapping")
        rules: dict[str, list[str]] = {}
        for key in (
            "statement_prefixes",
            "excluded_phrases",
            "named_verbs",
            "identity_prefixes",
        ):
            values = policy.get(key, [])
            if not isinstance(values, list) or any(
                not isinstance(value, str) or not normalize(value) for value in values
            ):
                raise ValueError("Natural memory rules must contain nonempty strings")
            rules[key] = [normalize(value) for value in values]
        plain = normalize(text)
        identified = names.get(plain)
        for prefix in rules["identity_prefixes"]:
            if plain.startswith(prefix + " "):
                identified = names.get(plain[len(prefix) + 1 :])
                break
        if "?" in text:
            identified = None
        now = time.monotonic()
        with self._lock:
            self._pending = {
                key: value
                for key, value in self._pending.items()
                if now - value[0] < 120
            }
            self._subjects = {
                key: value
                for key, value in self._subjects.items()
                if now - value[0] < 900
            }
            pending = self._pending.pop(identity, None)
            if identified and (identity in self._subjects or len(self._subjects) < 64):
                self._subjects[identity] = (now, identified)
            recent = self._subjects.get(identity)
        if identified:
            return Assertion(pending[1], identified) if pending else None
        if not capture:
            return None
        if any(value in plain for value in rules["excluded_phrases"]):
            return None
        candidate = re.split(r"(?<=[.!?])\s+", text.strip(), maxsplit=1)[0]
        if "?" in text or len(candidate) > 500 or candidate.startswith(('"', "«", "“")):
            return None
        plain = normalize(candidate)
        first_person = any(
            plain.startswith(prefix + " ") for prefix in rules["statement_prefixes"]
        )
        named = None
        for alias, person in sorted(
            names.items(), key=lambda item: len(item[0]), reverse=True
        ):
            if plain.startswith(alias + " "):
                tail = plain[len(alias) + 1 :]
                if any(tail.startswith(verb + " ") for verb in rules["named_verbs"]):
                    named = person
                    break
        if not first_person and named is None:
            return None
        owner = named or subject or (recent[1] if recent else "")
        if not owner:
            with self._lock:
                if len(self._pending) < 64:
                    self._pending[identity] = (now, candidate)
            return "clarify"
        return Assertion(candidate, owner)
