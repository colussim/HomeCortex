# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Reuse bounded answers without promoting model output to verified memory."""

import hashlib
import json
import logging
import sqlite3
import time
from collections.abc import Mapping, Sequence
from typing import Any

from services.quick_replies import normalize

MAXIMUM_QUESTION_CHARACTERS = 240
MAXIMUM_ANSWER_CHARACTERS = 2000
LIFETIME_SECONDS = 86400


class AnswerReuse:
    def __init__(self, store: Any, resources: Mapping):
        self.store = store
        policy = resources.get("response_reuse", {})
        if not isinstance(policy, Mapping):
            raise TypeError("Answer reuse policy must be a mapping")
        for name in (
            "question_prefixes",
            "excluded_words",
            "excluded_phrases",
            "unusable_replies",
        ):
            values = policy.get(name, [])
            if not isinstance(values, list) or any(
                not isinstance(value, str) or not normalize(value) for value in values
            ):
                raise ValueError(
                    "Answer reuse policy entries must be nonempty string lists"
                )
        self.prefixes = tuple(
            normalize(value) + " " for value in policy.get("question_prefixes", [])
        )
        self.excluded_words = set(
            normalize(" ".join(policy.get("excluded_words", []))).split()
        )
        self.excluded_phrases = tuple(
            normalize(value) for value in policy.get("excluded_phrases", [])
        )
        self.unusable_replies = tuple(
            normalize(value) for value in policy.get("unusable_replies", [])
        )

    def eligible(self, question: str, protected_terms: Sequence[str]) -> bool:
        if not 0 < len(question) <= MAXIMUM_QUESTION_CHARACTERS:
            return False
        normalized = normalize(question)
        words = set(normalized.split())
        return (
            normalized.startswith(self.prefixes)
            and not words.intersection(self.excluded_words)
            and not any(phrase in normalized for phrase in self.excluded_phrases)
            and not any(
                normalize(term) and normalize(term) in normalized
                for term in protected_terms
            )
        )

    def key(self, question: str, history: Sequence[dict], context: dict) -> str:
        normalized = normalize(question)
        anchor = []
        index = 0
        while index < len(history):
            item = history[index]
            if (
                item.get("role") == "user"
                and normalize(item.get("content", "")) == normalized
                and index + 1 < len(history)
                and history[index + 1].get("role") == "assistant"
            ):
                index += 2
            else:
                anchor.append(item)
                index += 1
        payload = json.dumps(
            {"question": normalized, "history": anchor, "context": context},
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(payload.encode()).hexdigest()

    def lookup(self, identity: int, key: str) -> str | None:
        try:
            answer = self.store.get_reusable_answer(identity, key, time.time())
        except sqlite3.Error:
            logging.getLogger(__name__).warning("Answer reuse read failed")
            return None
        if isinstance(answer, str) and self.acceptable(answer):
            return answer
        return None

    def acceptable(self, answer: str) -> bool:
        if not 0 < len(answer) <= MAXIMUM_ANSWER_CHARACTERS:
            return False
        normalized = normalize(answer)
        return (
            bool(normalized)
            and "?" not in answer
            and not any(phrase in normalized for phrase in self.unusable_replies)
        )

    def remember(self, identity: int, key: str, answer: str) -> None:
        if not self.acceptable(answer):
            return
        try:
            self.store.save_reusable_answer(
                identity, key, answer, time.time() + LIFETIME_SECONDS
            )
        except sqlite3.Error:
            logging.getLogger(__name__).warning("Answer reuse write failed")
