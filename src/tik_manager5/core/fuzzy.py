"""Filter text matching for the hub's panes and search (TM5-157).

TM4 filtered with a bag-of-characters ratio (``difflib.quick_ratio``), so ``lit`` matched
``tail`` as well as ``light``. Here a match has a rank: the text starts with the query
(best), a word in it does, the query is in it, or its letters appear in order (``chrA``
finds ``char_A``); anything else is no match. Case and ``_``, ``-``, ``.`` and spaces are
ignored for the in-order match. A query with several words matches when every word does,
and ranks by its worst word.

Standard library only, Python 3.9.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

__all__ = ["PREFIX", "SUBSEQUENCE", "SUBSTRING", "WORD_PREFIX", "best_rank", "rank"]

PREFIX, WORD_PREFIX, SUBSTRING, SUBSEQUENCE = 0, 1, 2, 3

_WORDS = re.compile(r"[^0-9a-z]+")


def _one(word: str, text: str) -> int | None:
    if text.startswith(word):
        return PREFIX
    if any(part.startswith(word) for part in _WORDS.split(text) if part):
        return WORD_PREFIX
    if word in text:
        return SUBSTRING
    letters = _WORDS.sub("", word)
    if not letters:
        return None
    rest = iter(_WORDS.sub("", text))
    if all(ch in rest for ch in letters):
        return SUBSEQUENCE
    return None


def rank(query: str, text: str) -> int | None:
    """How well ``text`` matches ``query`` (lower is better); None for no match. An empty
    query matches everything as a prefix."""
    return best_rank(query, [text])


def best_rank(query: str, texts: Iterable[str]) -> int | None:
    """The best ``rank`` over several fields (a work's name, DCC, creator...), where each
    query word may match a different field."""
    texts = [str(t or "").lower() for t in texts]
    words = str(query or "").lower().split()
    if not words:
        return PREFIX
    worst = PREFIX
    for word in words:
        found = [r for r in (_one(word, t) for t in texts) if r is not None]
        if not found:
            return None
        worst = max(worst, min(found))
    return worst
