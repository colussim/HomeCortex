# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Require external evidence for configured technical information questions."""

import re
from collections.abc import Mapping


def requires_search(question: str, resources: Mapping[str, object]) -> bool:
    if not isinstance(question, str) or not question.strip():
        return False
    normalized = ' '.join(re.findall(r'\w+', question.casefold()))
    groups = []
    for key in ('search_question_prefixes', 'search_required_topics'):
        values = resources.get(key, [])
        if not isinstance(values, list) or any(not isinstance(value, str) or not value.strip() for value in values):
            raise ValueError('Search routing resources must contain nonempty strings')
        groups.append([' '.join(re.findall(r'\w+', value.casefold())) for value in values])
    prefixes, topics = groups
    return any(normalized.startswith(prefix + ' ') for prefix in prefixes) and any(
        ' ' + topic + ' ' in ' ' + normalized + ' ' for topic in topics
    )
