"""Which ingestors can bring an element in, best first (decision 0012, point 4).

An ingestor written for the element's role comes first, then one written for its file
extension, then one that takes anything. The hub and the DCC rank the same way, so
the hub can offer "Ingest with" without asking the DCC on every click. Pure string
work, no file system calls.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

__all__ = ["MATCHES", "bundle_extensions", "ingestor_entry", "rank_ingestors"]

#: How well an ingestor matches an element, best first.
MATCHES = ("role", "extension", "any")


def ingestor_entry(cls: Any) -> dict[str, Any]:
    """What the hub needs to know about one ingestor class, as plain data."""
    doc = (getattr(cls, "__doc__", "") or "").strip().split("\n\n")[0]
    return {
        "name": str(cls.name),
        "label": str(cls.label or cls.name),
        "roles": [str(r) for r in cls.roles],
        "extensions": [str(e).lower() for e in cls.extensions],
        "modes": [str(m) for m in cls.modes],
        "description": " ".join(doc.split()),
    }


def bundle_extensions(element: Mapping[str, Any]) -> list[str] | None:
    """The extensions of a bundle element's pieces (``rank_ingestors``' ``folder``), or
    None when ``element`` is not a bundle."""
    if not element.get("bundled"):
        return None
    pieces = element.get("pieces") or {}
    found = {
        str(p.get("extension") or _suffix(str(p.get("path", "")))).lower()
        for p in pieces.values()
        if isinstance(p, Mapping)
    }
    if not pieces:  # a folder of frame sequences (TM5-166): the sequences' extensions
        sequences = [element["sequence"]] if element.get("sequence") else []
        sequences += [s for s in element.get("sequences") or () if isinstance(s, Mapping)]
        found |= {_suffix(str(s.get("pattern", ""))) for s in sequences}
    return sorted(found - {""})


def _suffix(path: str) -> str:
    name = str(path).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    return "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""


def rank_ingestors(
    entries: Iterable[Mapping[str, Any]],
    role: str,
    path: str,
    mode: str | None = None,
    *,
    folder: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    """The entries that accept a ``role`` element at ``path`` (in ``mode`` when given),
    best match first, each with ``match`` set to one of :data:`MATCHES`. Within a
    match the given order (the registry's load order) is kept.

    An entry's ``extensions`` are a gate; its ``roles`` only rank it. One written for
    other roles still takes a file of its extensions (match ``"extension"``); one with
    roles and no extensions takes only its roles.

    ``folder`` says ``path`` is a bundle's folder and lists its pieces' extensions: an
    ingestor written for extensions takes the folder only when it takes every one of
    them (an image plane takes a folder of .jpg sequences; an Alembic ingestor never
    takes a playblast folder)."""
    suffix = "" if folder is not None else _suffix(path)
    inside = {str(e).lower() for e in folder or ()}
    ranked: list[tuple[int, int, dict[str, Any]]] = []
    for order, entry in enumerate(entries):
        roles = list(entry.get("roles") or ())
        extensions = [str(e).lower() for e in entry.get("extensions") or ()]
        if mode is not None and mode not in (entry.get("modes") or ()):
            continue
        if extensions and folder is not None and not (inside and inside <= set(extensions)):
            continue
        if extensions and suffix and suffix not in extensions:
            continue
        if roles and role not in roles:
            # Written for other roles, it still takes a file of its extensions, ranked
            # below the ingestors written for this role (TM4 matched by extension, so a
            # Trigger rig's .mb references like any Maya scene).
            if not extensions or not (suffix or inside):
                continue
            match = "extension"
        else:
            match = "role" if roles else "extension" if extensions else "any"
        ranked.append((MATCHES.index(match), order, dict(entry, match=match)))
    return [entry for _rank, _order, entry in sorted(ranked, key=lambda r: r[:2])]
