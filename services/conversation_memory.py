# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Restore a bounded conversation cache from its persistent store."""

import threading
from collections import deque


class ConversationMemory:
    def __init__(self, store, max_turns: int):
        if type(max_turns) is not int or max_turns < 1:
            raise ValueError("Conversation cache size must be positive")
        self.store = store
        self.max_turns = max_turns
        self._cache: dict[int, deque[dict[str, str]]] = {}
        self._lock = threading.RLock()

    def get(self, satellite_id: int) -> deque:
        with self._lock:
            if satellite_id not in self._cache:
                history = self.store.get_history(satellite_id, limit=self.max_turns)
                self._cache[satellite_id] = deque(history, maxlen=self.max_turns * 2)
            return self._cache[satellite_id]

    def append(self, satellite_id: int, role: str, content: str):
        with self._lock:
            self.get(satellite_id).append({"role": role, "content": content})

    def clear(self, satellite_id: int):
        with self._lock:
            # Keep the cache intact if durable deletion fails.
            self.store.clear_history(satellite_id)
            self._cache.pop(satellite_id, None)
