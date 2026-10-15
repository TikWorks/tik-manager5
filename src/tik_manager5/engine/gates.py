"""Publish gates: what a publish version must show about its validators (decision 0012).

TM4 enforced validation only in its publish dialog; a script could publish around it. TM5's
engine checks every commit, whatever made it (the hub, a DCC, ``tik publish``, a farm, the
inbox): the caller hands over each validator's result, and the commit is refused when

- a validator failed and was not ignored,
- a validator that may not be ignored failed (ignored or not),
- a failed validator was ignored without a reason,
- a validator the category requires (its ``validations``) has no result, or did not run.

A required validator that does not exist in the DCC that published is recorded as
``unavailable`` and does not block, as in TM4: the category's contract is the same in every
DCC, and not every DCC has every check.

Every result goes into the publish version (``body.validations``), so who ignored what, and
why, stays with the files.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from tik_manager5.engine.errors import PublishError

__all__ = ["STATES", "PublishGateError", "check_validations"]

#: A validator result's state. ``unavailable``: not loaded in this DCC; ``skipped``: it ran
#: and said it does not apply; ``not_run``: it never ran (an earlier check stopped the run).
STATES = ("ok", "warning", "failed", "skipped", "unavailable", "not_run")


class PublishGateError(PublishError):
    """A commit the validators do not allow. ``problems`` says why, one line each."""

    def __init__(self, problems: Sequence[str]):
        self.problems = list(problems)
        super().__init__("The publish was refused: " + "; ".join(self.problems))


def _entry(raw: Mapping[str, Any]) -> dict[str, Any]:
    plugin = str(raw.get("plugin") or "").strip()
    if not plugin:
        raise PublishError("a validator result needs the plugin's name")
    state = str(raw.get("state") or "")
    if state not in STATES:
        raise PublishError(f"validator {plugin}: state must be one of {', '.join(STATES)}")
    entry = {
        "plugin": plugin,
        "label": str(raw.get("label") or plugin),
        "version": str(raw.get("version") or ""),
        "target": str(raw.get("target") or "scene"),
        "state": state,
        "message": str(raw.get("message") or ""),
        "ignorable": bool(raw.get("ignorable", True)),
        "ignored": bool(raw.get("ignored", False)),
    }
    reason = str(raw.get("reason") or "").strip()
    if entry["ignored"]:
        entry["reason"] = reason
    if raw.get("fixed"):
        entry["fixed"] = True
    return entry


def check_validations(
    validations: Iterable[Mapping[str, Any]] | None, required: Iterable[str] = ()
) -> list[dict[str, Any]]:
    """The results as the publish version records them; raises :class:`PublishGateError`
    with every problem when they do not allow the publish."""
    entries = [_entry(v) for v in validations or ()]
    problems: list[str] = []
    seen: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if entry["plugin"] in seen:
            raise PublishError(f"validator {entry['plugin']} has two results")
        seen[entry["plugin"]] = entry
        if entry["state"] != "failed":
            continue
        name = entry["label"]
        if not entry["ignored"]:
            problems.append(f"{name} failed: {entry['message'] or 'no message'}")
        elif not entry["ignorable"]:
            problems.append(f"{name} failed and may not be ignored")
        elif not entry.get("reason"):
            problems.append(f"{name} was ignored without a reason")
    for name in dict.fromkeys(required):
        entry = seen.get(name)
        if entry is None:
            problems.append(f"{name} is required by the category and did not run")
        elif entry["state"] == "not_run":
            problems.append(f"{entry['label']} is required by the category and did not run")
    if problems:
        raise PublishGateError(problems)
    return entries
