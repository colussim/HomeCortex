# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from threading import Lock
from typing import Any, Literal

from services.home_command_routing import HomeCommandRouting
from services.quick_replies import normalize
from services.thread_context import Scope, current_thread, owner, scope

type Service = Literal["turn_off", "turn_on"]
type Targets = tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class _Reference:
    expires: float
    question: str
    reply: str
    targets: Targets
    service: Service


class LightReferences:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._pending: dict[Scope, _Reference] = {}
        self._lock = Lock()

    def remember(
        self,
        identity: int,
        question: str,
        reply: str,
        targets: Targets,
        *,
        service: Service = "turn_off",
    ) -> None:
        with self._lock:
            now = self._clock()
            self._pending = {
                key: entry
                for key, entry in self._pending.items()
                if entry.expires > now
            }
            if len(self._pending) >= 256:
                self._pending.pop(next(iter(self._pending)))
            self._pending[scope(identity)] = _Reference(
                now + 120, question, reply, targets, service
            )

    def clear(self, identity: int) -> None:
        with self._lock:
            self._pending = {
                key: value
                for key, value in self._pending.items()
                if owner(key) != identity
            }

    def take(self, identity: int, service: Service | None = "turn_off") -> Targets:
        with self._lock:
            entry = self._pending.pop(scope(identity), None)
        if not entry or entry.service != service or entry.expires <= self._clock():
            return ()
        # History can invalidate a reference but never supply a control target.
        thread = current_thread.get()
        if thread and thread.history[-2:] != [
            {"role": "user", "content": entry.question},
            {"role": "assistant", "content": entry.reply},
        ]:
            return ()
        return entry.targets


@dataclass(frozen=True)
class Followup:
    service: Service
    singular: bool = False


def light_followup(
    text: str,
    commands: HomeCommandRouting,
    policy: Mapping[str, Any],
) -> Followup | None:
    phrase = normalize(text)
    for _ in range(4):
        prefix = next(
            (
                p
                for p in (*commands.wake_phrases, *commands.prefixes)
                if phrase.startswith(p + " ")
            ),
            None,
        )
        if not prefix:
            break
        phrase = phrase.removeprefix(prefix + " ")
    for suffix in commands.prefixes:
        phrase = phrase.removesuffix(" " + suffix)
    for service in ("turn_off", "turn_on"):
        if any(phrase == normalize(command) for command in policy.get(service, ())):
            return Followup(service)
        if any(
            phrase == normalize(command) for command in policy.get(service + "_one", ())
        ):
            return Followup(service, singular=True)
    return None
