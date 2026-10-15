"""Small iteration helpers that keep the engine on Python 3.9 (DCCs of 2022 and later run
it in process; TM5-156)."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Any

__all__ = ["zip_equal"]


def zip_equal(*iterables: Iterable[Any]) -> Iterator[tuple[Any, ...]]:
    """``zip(..., strict=True)``, which Python 3.9 lacks: raises ValueError when the
    iterables have different lengths."""
    sentinel = object()
    iterators = [iter(i) for i in iterables]
    while True:
        items = tuple(next(it, sentinel) for it in iterators)
        done = [item is sentinel for item in items]
        if all(done):
            return
        if any(done):
            raise ValueError("zip_equal() arguments have different lengths")
        yield items
