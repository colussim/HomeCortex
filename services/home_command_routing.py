# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Keep advice about device actions out of the command execution path."""

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass


def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(re.findall(r"[^\W_]+", plain))


def _phrases(values: object) -> tuple[str, ...]:
    if not isinstance(values, (list, tuple)) or any(
        not isinstance(value, str) or not value.strip() for value in values
    ):
        raise ValueError("Command routing phrases must be nonempty strings")
    normalized = {_normalize(value) for value in values}
    if "" in normalized:
        raise ValueError("Command routing phrases must contain words")
    return tuple(sorted(normalized, key=len, reverse=True))


@dataclass(frozen=True)
class HomeCommandRouting:
    actions: tuple[str, ...]
    prefixes: tuple[str, ...]
    negations: tuple[str, ...]
    questions: tuple[str, ...]
    lights_on: tuple[str, ...]
    lights_off: tuple[str, ...]
    uncertain_prefixes: tuple[str, ...] = ()
    missing_action_reply: str = ""
    wake_phrases: tuple[str, ...] = ()
    generic_targets: tuple[str, ...] = ()
    articles: tuple[str, ...] = ()
    action_completed_reply: str = "Done."
    action_failed_reply: str = "I could not control that light."

    @classmethod
    def from_resources(
        cls, resources: Mapping[str, object], assistant_names: Sequence[str] = ()
    ) -> HomeCommandRouting:
        if not isinstance(resources, Mapping):
            raise TypeError("Command routing resources must be a mapping")
        missing_action_reply = resources.get("ha_missing_action_reply", "")
        if not isinstance(missing_action_reply, str):
            raise TypeError("Missing action reply must be a string")
        completed_reply = resources.get("ha_named_action_completed", "Done.")
        failed_reply = resources.get("ha_named_action_failed", "I could not control that light.")
        if (not isinstance(completed_reply, str) or not isinstance(failed_reply, str)
                or not completed_reply.strip() or not failed_reply.strip()):
            raise TypeError("Action replies must be nonempty strings")
        prefixes = _phrases(resources.get("ha_command_prefixes", []))
        names = _phrases(tuple(assistant_names))
        wake_prefixes = _phrases(resources.get("wake_only_prefixes", []))
        return cls(
            actions=_phrases(resources.get("ha_action_verbs", [])),
            prefixes=tuple(
                sorted(
                    set(prefixes + _phrases(tuple(assistant_names))),
                    key=len,
                    reverse=True,
                )
            ),
            negations=_phrases(resources.get("ha_command_negations", [])),
            questions=_phrases(resources.get("ha_command_question_markers", [])),
            lights_on=_phrases(resources.get("ha_lights_on_verbs", [])),
            lights_off=_phrases(resources.get("ha_lights_off_verbs", [])),
            uncertain_prefixes=_phrases(resources.get("ha_uncertain_action_prefixes", [])),
            missing_action_reply=missing_action_reply,
            wake_phrases=tuple(sorted(
                set(names).union(prefix + " " + name for prefix in wake_prefixes for name in names),
                key=len,
                reverse=True,
            )),
            generic_targets=_phrases(resources.get("ha_generic_targets", [])),
            articles=_phrases(resources.get("ha_target_articles", [])),
            action_completed_reply=completed_reply,
            action_failed_reply=failed_reply,
        )

    def named_light_command(self, text: str, aliases: Mapping[str, str]) -> tuple[str, str] | None:
        service = self.light_service(text)
        if service is None or self.is_generic_command(text):
            return None
        command = self._command(text)
        action = self._match(command, self.lights_on + self.lights_off)
        if action is None:
            return None
        target = command[len(action) :].strip()
        article = self._match(target, self.articles)
        if article is not None:
            target = target[len(article) :].strip()
        matches = {
            entity_id for alias, entity_id in aliases.items()
            if isinstance(alias, str) and isinstance(entity_id, str)
            and re.fullmatch(r"light\.[a-z0-9_]+", entity_id)
            and _normalize(alias) == target
        }
        return (service, next(iter(matches))) if len(matches) == 1 else None

    def is_generic_command(self, text: str) -> bool:
        command = self._command(text)
        actions = tuple(sorted(set(self.actions + self.lights_on + self.lights_off), key=len, reverse=True))
        action = self._match(command, actions)
        if action is None:
            return False
        target = command[len(action) :].strip()
        article = self._match(target, self.articles)
        if article is not None:
            target = target[len(article) :].strip()
        return target in self.generic_targets

    def room_light_command(
        self, text: str, groups: Mapping[str, object]
    ) -> tuple[str, str] | None:
        service = self.light_service(text)
        command = self._command(text)
        actions = tuple(sorted(self.lights_on + self.lights_off, key=len, reverse=True))
        action = self._match(command, actions)
        if service is None or action is None:
            return None
        target = command[len(action) :].strip()
        article = self._match(target, self.articles)
        if article is not None:
            target = target[len(article) :].strip()
        matches = [
            name for name in groups
            if isinstance(name, str) and _normalize(name) == target and target
        ]
        return (service, matches[0]) if len(matches) == 1 else None

    def is_wake_only(self, text: str) -> bool:
        remaining = _normalize(text)
        for _ in range(4):
            phrase = self._match(remaining, self.wake_phrases)
            if phrase is None:
                return False
            remaining = remaining[len(phrase) :].strip()
            if not remaining:
                return True
        return False

    def _command(self, text: str) -> str:
        command = _normalize(text)
        if set(command.split()).intersection(self.negations):
            return ""
        if any(" " + phrase + " " in " " + command + " " for phrase in self.questions):
            return ""
        for _ in range(4):
            prefix = self._match(command, self.prefixes)
            if prefix is None:
                break
            command = command[len(prefix) :].strip()
        return command

    @staticmethod
    def _match(command: str, phrases: tuple[str, ...]) -> str | None:
        return next(
            (
                phrase
                for phrase in phrases
                if command == phrase or command.startswith(phrase + " ")
            ),
            None,
        )

    def is_command(self, text: str) -> bool:
        return self._match(self._command(text), self.actions) is not None

    def light_service(self, text: str) -> str | None:
        command = self._command(text)
        if self._match(command, self.lights_on):
            return "turn_on"
        if self._match(command, self.lights_off):
            return "turn_off"
        return None

    def needs_action(self, text: str, aliases: Mapping[str, str]) -> bool:
        command = self._command(text)
        if not self.missing_action_reply or not command or self._match(command, self.actions):
            return False
        prefix = self._match(command, self.uncertain_prefixes)
        if prefix is not None:
            command = command[len(prefix) :].strip()
        return bool(command) and any(
            isinstance(alias, str)
            and isinstance(entity_id, str)
            and entity_id.startswith(("light.", "switch.", "cover.", "climate.", "fan.", "lock.", "media_player."))
            and _normalize(alias) == command
            for alias, entity_id in aliases.items()
        )
