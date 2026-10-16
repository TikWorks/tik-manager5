"""Pre-flight checks before a save, increment, ingest, new work or open (TM5-153).

TM4 warned in its own dialogs, after the fact and one modal at a time, when the scene's
fps or frame range differed from the metadata, and when the DCC's version differed from a
hidden ``<dcc>_version`` metadata key, compared as exact strings. Its farm and API paths
skipped the checks (``ignore_checks=True``).

Here one engine function compares what a DCC reports about its open scene with the
resolved metadata and returns structured findings, so the hub, the DCC, the CLI and a
farm all behave alike:

* ``fps``, compared with a tolerance, never as exact floats;
* ``frame_range``, all four values: the animation range is the shot's range widened by
  its handles (``pre_handle``, ``post_handle``) and then its rolls (``pre_roll``,
  ``post_roll``); the playback range is the shot's range with handles. A DCC with one
  range (Nuke, Blender, 3ds Max) is compared on the range with handles;
* ``dcc_version``: the running DCC against the version the project pins, as a version
  spec (``2025``, ``2025.*``, ``>=20.5,<21``) from the ``dcc_versions`` metadata
  (``{"maya": "2025", "houdini": ">=20.5,<21"}``) or TM4's ``<dcc>_version`` keys;
* ``work_dcc_version``: the work was last saved in a newer major version than this one.

The project's ``checks`` settings say, per check, ``warn`` (the default), ``block`` (the
save is refused until the scene is fixed) or ``off``. Standard library only, and Python
3.9 syntax: DCC handlers import it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any

from tik_manager5.core.dccs import display_name

__all__ = [
    "ACTIONS",
    "CHECKS",
    "Finding",
    "VersionSpec",
    "expected_ranges",
    "pinned_version",
    "preflight",
    "version_numbers",
]

#: What a pre-flight runs before.
ACTIONS = ("save", "increment", "ingest", "new_work", "open", "publish")
#: The checks, and what the ``checks`` settings may say for each.
CHECKS = ("fps", "frame_range", "dcc_version")
POLICIES = ("warn", "block", "off")
FPS_TOLERANCE = 1e-3
FRAME_TOLERANCE = 1e-6


@dataclass
class Finding:
    """One thing about the scene that differs from the project."""

    key: str  # fps, frame_range, dcc_version, work_dcc_version
    message: str
    scene: Any = None
    expected: Any = None
    #: The scene can be made to match (set its fps or ranges).
    fixable: bool = False
    #: The project's ``checks`` setting says ``block``: the action is refused.
    blocking: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# -- versions ------------------------------------------------------------------------------


def version_numbers(text: Any) -> tuple[int, ...]:
    """``(20, 5, 410)`` for ``"20.5.410"``, ``(15, 1, 2)`` for ``"15.1v2"``, ``(2025,)``
    for ``"Maya 2025"``; ``()`` when it names no number."""
    return tuple(int(n) for n in re.findall(r"\d+", str(text or "")))


_CLAUSE = re.compile(r"^\s*(>=|<=|==|!=|>|<|=)?\s*([0-9][0-9a-zA-Z.]*?)(\.\*)?\s*$")


@dataclass(frozen=True)
class VersionSpec:
    """A version constraint: comma-separated clauses that must all hold. A bare version
    (``2025``, ``2025.2``, ``2025.*``) matches every version it is a prefix of; ``>=``,
    ``<=``, ``>``, ``<``, ``==`` and ``!=`` compare numerically (``20.10`` > ``20.9``)."""

    text: str
    clauses: tuple[tuple[str, tuple[int, ...]], ...]

    @classmethod
    def parse(cls, text: str) -> VersionSpec:
        clauses = []
        for part in str(text).split(","):
            if not part.strip():
                continue
            match = _CLAUSE.match(part)
            numbers = version_numbers(match.group(2)) if match else ()
            if not match or not numbers:
                raise ValueError(f"{part.strip()!r} is not a version like 2025, 2025.* or >=20.5")
            op = match.group(1) or "prefix"
            clauses.append(("prefix" if op in ("=", "prefix") else op, numbers))
        if not clauses:
            raise ValueError("an empty version spec")
        return cls(str(text).strip(), tuple(clauses))

    def matches(self, version: Any) -> bool:
        found = version_numbers(version)
        if not found:
            return False
        for op, wanted in self.clauses:
            if op == "prefix":
                if found[: len(wanted)] != wanted:
                    return False
                continue
            width = max(len(found), len(wanted))
            a = found + (0,) * (width - len(found))
            b = wanted + (0,) * (width - len(wanted))
            ok = {
                ">=": a >= b,
                "<=": a <= b,
                ">": a > b,
                "<": a < b,
                "==": a == b,
                "!=": a != b,
            }[op]
            if not ok:
                return False
        return True


#: TM4's metadata keys for the pinned versions, by DCC (``3dsmax`` is also ``max``).
_ALIASES = {"3dsmax": ("3dsmax", "max")}


def pinned_version(metadata: Mapping[str, Any], dcc: str) -> str:
    """The version spec the project pins for ``dcc``: ``dcc_versions[dcc]``, else TM4's
    ``<dcc>_version``; "" when none."""
    dcc = str(dcc or "").lower()
    names = _ALIASES.get(dcc, (dcc,))
    table = metadata.get("dcc_versions")
    if isinstance(table, Mapping):
        for name in names:
            found = table.get(name)
            if found not in (None, ""):
                return str(found).strip()
    for name in names:
        found = metadata.get(f"{name}_version")
        if found not in (None, ""):
            return str(found).strip()
    return ""


# -- frame ranges --------------------------------------------------------------------------


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def expected_ranges(
    metadata: Mapping[str, Any], single_range: bool = False
) -> tuple[float, float, float, float] | None:
    """``(animation start, playback start, playback end, animation end)`` the metadata
    asks for: the shot's range with handles is the playback range; the rolls widen it to
    the animation range. A DCC with one range gets the range with handles four times over
    as ``(lo, lo, hi, hi)``. None without a start and an end frame."""
    start, end = _number(metadata.get("start_frame")), _number(metadata.get("end_frame"))
    if start is None or end is None or start > end:
        return None
    pre_handle = _number(metadata.get("pre_handle")) or 0.0
    post_handle = _number(metadata.get("post_handle")) or 0.0
    low, high = start - max(pre_handle, 0.0), end + max(post_handle, 0.0)
    if single_range:
        return (low, low, high, high)
    pre_roll = _number(metadata.get("pre_roll")) or 0.0
    post_roll = _number(metadata.get("post_roll")) or 0.0
    return (low - max(pre_roll, 0.0), low, high, high + max(post_roll, 0.0))


def _frame(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:g}"


def _range_text(ranges, single: bool) -> str:
    if single:
        return f"{_frame(ranges[1])}-{_frame(ranges[2])}"
    return (
        f"{_frame(ranges[1])}-{_frame(ranges[2])} "
        f"(animation {_frame(ranges[0])}-{_frame(ranges[3])})"
    )


# -- the check -----------------------------------------------------------------------------


def preflight(
    metadata: Mapping[str, Any],
    scene: Mapping[str, Any],
    *,
    policies: Mapping[str, str] | None = None,
    work_dcc_version: str = "",
    action: str = "save",
    profile_version: str = "",
) -> list[Finding]:
    """What in the open scene differs from the project before ``action``.

    ``scene``: ``dcc``, ``dcc_version``, ``fps`` (None: the DCC has none), ``ranges``
    (four numbers, or None), ``single_range``. ``policies``: ``{check: warn|block|off}``.
    Before ``open`` the scene is not loaded yet, so only the versions are checked.
    ``profile_version`` is the version the DCC's launch profile asks for (TM5-174); the
    metadata's pin wins over it, as when the hub picked the executable."""
    policies = {k: str(v) for k, v in (policies or {}).items()}

    def policy(check: str) -> str:
        found = policies.get(check, "warn")
        return found if found in POLICIES else "warn"

    out: list[Finding] = []
    dcc = str(scene.get("dcc") or "")
    name = display_name(dcc)
    running = str(scene.get("dcc_version") or "")
    if action != "open":
        wanted_fps = _number(metadata.get("fps"))
        fps = _number(scene.get("fps"))
        if policy("fps") != "off" and wanted_fps and fps and abs(fps - wanted_fps) > FPS_TOLERANCE:
            out.append(
                Finding(
                    "fps",
                    f"The scene runs at {_frame(round(fps, 3))} fps; the project says "
                    f"{_frame(wanted_fps)} fps.",
                    scene=fps,
                    expected=wanted_fps,
                    fixable=True,
                    blocking=policy("fps") == "block",
                )
            )
        single = bool(scene.get("single_range"))
        wanted = expected_ranges(metadata, single)
        ranges = scene.get("ranges")
        if policy("frame_range") != "off" and wanted is not None and ranges:
            found = tuple(float(v) for v in ranges)
            if len(found) == 4 and any(
                abs(found[i] - wanted[i]) > FRAME_TOLERANCE for i in range(4)
            ):
                out.append(
                    Finding(
                        "frame_range",
                        f"The scene's frame range is {_range_text(found, single)}; the "
                        f"project says {_range_text(wanted, single)}.",
                        scene=list(found),
                        expected=list(wanted),
                        fixable=True,
                        blocking=policy("frame_range") == "block",
                    )
                )
    pinned = pinned_version(metadata, dcc) or str(profile_version or "").strip()
    if policy("dcc_version") != "off" and pinned and running:
        try:
            spec = VersionSpec.parse(pinned)
        except ValueError:
            spec = None
        if spec is None or not spec.matches(running):
            out.append(
                Finding(
                    "dcc_version",
                    f"This is {name} {running}; the project pins {name} {pinned}."
                    + ("" if spec is not None else " (That pin is not a readable version.)"),
                    scene=running,
                    expected=pinned,
                    blocking=policy("dcc_version") == "block" and spec is not None,
                )
            )
    saved = version_numbers(work_dcc_version)
    if running and saved and version_numbers(running)[:1] < saved[:1]:
        out.append(
            Finding(
                "work_dcc_version",
                f"The work was last saved in {name} {work_dcc_version}; this is {name} "
                f"{running}. An older version can lose what the newer one wrote.",
                scene=running,
                expected=str(work_dcc_version),
            )
        )
    return out
