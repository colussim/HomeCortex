# Author: Emmanuel COLUSSI
# Copyright (c) 2026 Emmanuel COLUSSI
# SPDX-License-Identifier: MIT
"""Require external evidence for configured technical information questions."""

import re
from collections.abc import Mapping


def _resource_list(resources: Mapping[str, object], key: str) -> list[str]:
    values = resources.get(key, [])
    if not isinstance(values, list) or any(not isinstance(value, str) or not value.strip() for value in values):
        raise ValueError('Search routing resources must contain nonempty strings')
    return values


def requires_search(question: str, resources: Mapping[str, object]) -> bool:
    if not isinstance(question, str) or not question.strip():
        return False
    normalized = ' '.join(re.findall(r'\w+', question.casefold()))
    groups = []
    for key in ('search_question_prefixes', 'search_required_topics', 'search_private_state_phrases'):
        values = _resource_list(resources, key)
        groups.append([' '.join(re.findall(r'\w+', value.casefold())) for value in values])
    prefixes, topics, private_states = groups
    patterns = _resource_list(resources, 'search_required_patterns')
    padded = ' ' + normalized + ' '
    if any(' ' + phrase + ' ' in padded for phrase in private_states):
        return False
    if not any(normalized.startswith(prefix + ' ') for prefix in prefixes):
        return False
    if any(' ' + topic + ' ' in padded for topic in topics):
        return True
    try:
        return any(re.search(pattern, normalized) for pattern in patterns)
    except re.PatternError as error:
        raise ValueError('Search routing patterns must be valid regular expressions') from error
