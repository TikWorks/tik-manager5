"""What the browser panes show for a selection, a filter, chips and a sort (TM5-157).

Pure functions over ``project.tree`` nodes and the rows the hub already holds: no Qt and
no engine calls, so a change of filter or sort is one pass in memory however many works
and versions a project has (no file is looked at per row).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from tik_manager5.core.dccs import display_name, normalise
from tik_manager5.core.fuzzy import best_rank

__all__ = [
    "SORTS",
    "categories_for",
    "filter_versions",
    "filter_works",
    "is_mine",
    "tree_matches",
]

#: The works list's sort choices, in menu order: key -> label. Every sort ends on the
#: work's id, so equal rows keep one order (never a wall clock).
SORTS = {
    "category": "Category, then name",
    "name": "Name",
    "versions": "Most versions",
    "creator": "Creator",
    "dcc": "DCC",
}


def _name(work: dict[str, Any]) -> str:
    return str(work.get("label") or work.get("name") or "").lower()


_SORT_KEYS = {
    "category": lambda w: (str(w.get("category_label", "")).lower(), _name(w)),
    "name": lambda w: (_name(w),),
    "versions": lambda w: (-int(w.get("version_count") or 0), _name(w)),
    "creator": lambda w: (str(w.get("created_by") or "").lower(), _name(w)),
    "dcc": lambda w: (display_name(w.get("dcc")).lower(), _name(w)),
}


def _rank(query: str | Sequence[str], fields: list[str]) -> int | None:
    """``best_rank`` for one query, or the best over several (filter pills): a row shows
    when it matches any of them. No terms matches everything."""
    if isinstance(query, str):
        return best_rank(query, fields)
    terms = [t for t in query if str(t or "").strip()]
    if not terms:
        return best_rank("", fields)
    found = [r for r in (best_rank(t, fields) for t in terms) if r is not None]
    return min(found) if found else None


def _has_query(query: str | Sequence[str]) -> bool:
    if isinstance(query, str):
        return bool(query.strip())
    return any(str(t or "").strip() for t in query)


def is_mine(work: dict[str, Any], me: str) -> bool:
    """``me`` made the work or saved a version of it (``version_authors``)."""
    if not me:
        return False
    return str(work.get("created_by") or "") == me or me in (work.get("version_authors") or ())


def filter_works(
    works: Iterable[dict[str, Any]],
    query: str | Sequence[str] = "",
    *,
    mine: bool = False,
    assigned: bool = False,
    this_dcc: bool = False,
    me: str = "",
    dcc: str | None = None,
    sort: str = "category",
) -> list[dict[str, Any]]:
    """The works to list. ``query`` matches the name, category, DCC and creator (best
    matches first when there is one); a list of queries (filter pills) shows works that
    match any. ``mine``: works ``me`` created or saved a version of; ``assigned``: works
    in tasks ``me`` is assigned to (a work's ``task_assignees``); ``this_dcc``: works of
    the DCC the hub is attached to."""
    want_dcc = normalise(dcc) if dcc else None
    out = []
    for work in works:
        if mine and not is_mine(work, me):
            continue
        if assigned and me not in (work.get("task_assignees") or ()):
            continue
        if this_dcc and want_dcc and normalise(work.get("dcc")) != want_dcc:
            continue
        found = _rank(
            query,
            [
                str(work.get("label") or ""),
                str(work.get("category_label") or ""),
                display_name(work.get("dcc")),
                str(work.get("created_by") or ""),
            ],
        )
        if found is None:
            continue
        out.append((found, work))
    key = _SORT_KEYS.get(sort, _SORT_KEYS["category"])
    ranked = _has_query(query)
    out.sort(key=lambda pair: ((pair[0],) if ranked else ()) + key(pair[1]) + (pair[1]["id"],))
    return [work for _rank, work in out]


def filter_versions(
    versions: Iterable[dict[str, Any]], query: str | Sequence[str]
) -> list[dict[str, Any]]:
    """Versions whose number (``v012``), notes or author match ``query`` (any of them, for
    a list); the order kept."""
    if not _has_query(query):
        return list(versions)
    out = []
    for version in versions:
        record = version.get("record") or {}
        body = record.get("body") or {}
        fields = [
            str(version.get("number_text") or ""),
            str(version.get("notes") or ""),
            str(body.get("author") or record.get("created_by") or ""),
        ]
        if _rank(query, fields) is not None:
            out.append(version)
    return out


def tree_matches(nodes: dict[str, dict[str, Any]], query: str) -> set[str] | None:
    """The tree nodes to show for ``query``: each matching subproject, task or category,
    every node above it (so a match keeps its place) and everything below it. None when
    there is no query (show all)."""
    if not str(query or "").strip():
        return None
    children: dict[str | None, list[str]] = {}
    for node in nodes.values():
        children.setdefault(node.get("parent_id"), []).append(node["id"])
    shown: set[str] = set()
    below: set[str] = set()  # nodes whose subtree is already shown
    for node in nodes.values():
        if node.get("kind") not in ("subproject", "task", "category"):
            continue
        if best_rank(query, [str(node.get("label") or node.get("name") or "")]) is None:
            continue
        current = nodes.get(node.get("parent_id") or "")
        while current is not None and current["id"] not in shown:
            shown.add(current["id"])
            current = nodes.get(current.get("parent_id") or "")
        stack = [node["id"]]
        while stack:
            node_id = stack.pop()
            if node_id in below:
                continue
            below.add(node_id)
            shown.add(node_id)
            stack.extend(children.get(node_id, []))
    return shown


def categories_for(
    nodes: dict[str, dict[str, Any]],
    selected: Iterable[dict[str, Any]],
    everything_below: bool = False,
) -> list[dict[str, Any]]:
    """The categories whose works the selection shows: a category itself, a task's
    categories, and for a subproject (or the project) the categories of its own tasks,
    or of every task below it with ``everything_below`` (TM4's Get Tasks Recursively).
    One pass over the nodes the hub holds: no disk walk."""
    children: dict[str | None, list[dict[str, Any]]] = {}
    for node in nodes.values():
        children.setdefault(node.get("parent_id"), []).append(node)
    out: dict[str, dict[str, Any]] = {}

    def tasks_under(node_id: str) -> list[dict[str, Any]]:
        found = []
        stack = [node_id]
        while stack:
            for child in children.get(stack.pop(), []):
                if child["kind"] == "task":
                    found.append(child)
                elif child["kind"] == "subproject" and everything_below:
                    stack.append(child["id"])
        return found

    for node in selected:
        kind = node.get("kind")
        if kind == "category":
            out[node["id"]] = node
            continue
        tasks = [node] if kind == "task" else tasks_under(node["id"])
        for task in tasks:
            for child in children.get(task["id"], []):
                if child["kind"] == "category":
                    out[child["id"]] = child
    return sorted(out.values(), key=lambda c: (int(c.get("order") or 0), c["id"]))
