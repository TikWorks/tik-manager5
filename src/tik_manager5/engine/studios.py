"""Known studios and the studio chosen for each project: the studio lock (decision 0013).

A machine knows several studios (``KnownStudios``, a small file next to the user's settings).
Each engine picks the studio of its own project, so a freelancer's Studio X project uses
Studio X's folder while their own projects use their own studio, in one session and with
no restart. The order (:func:`choose_studio`):

1. the known studio that **accepted** the project (its ``studio_project`` record): the
   studio side of the binding is the authority, whatever the project's own annotation says;
2. the studio the project's ``studio`` annotation names, found by uid among the known
   studios, then through its roots hint (where that studio was last seen);
3. for a project bound to a studio this machine cannot find: none, and the project is
   **read-only** until Locate studio is given a folder with the matching uid;
4. ``TIK_STUDIO``, a process-only override (never saved), refused for a bound project
   whose uid differs;
5. the user's default studio (``general.studio_folder``), for personal projects.
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tik_manager5.core.errors import TikError
from tik_manager5.core.paths import SYSTEMS, current_system
from tik_manager5.engine.errors import StudioNotFound, WrongKind
from tik_manager5.engine.settings import (
    STUDIO_ENV,
    Studio,
    UserSettings,
    short_uid,
    studio_folder,
    user_settings_path,
)

if TYPE_CHECKING:
    from tik_manager5.engine.auth import Principal

__all__ = [
    "KNOWN_STUDIOS_FILE",
    "KnownStudio",
    "KnownStudios",
    "StudioChoice",
    "choose_studio",
    "open_studio",
    "binding_for",
    "is_default",
    "forget_studio",
    "project_rows",
    "release_effect",
]

#: The known studios, next to the user's settings file.
KNOWN_STUDIOS_FILE = "studios.json"


def known_studios_path() -> Path:
    return user_settings_path().parent / KNOWN_STUDIOS_FILE


@dataclass
class KnownStudio:
    """A studio this machine has opened: its uid, name and folder per OS."""

    uid: str
    name: str = ""
    folders: dict[str, str] = field(default_factory=dict)
    #: When this machine last opened it, by this machine's clock (display only).
    last_seen: str = ""

    def folder(self, system: str | None = None) -> str:
        return self.folders.get(system or current_system(), "")

    def to_dict(self) -> dict[str, Any]:
        return {
            "uid": self.uid,
            "name": self.name,
            "folders": dict(self.folders),
            "last_seen": self.last_seen,
        }


@dataclass
class KnownStudios:
    """The studios this person knows on this machine (``studios.json``), most recently opened
    (Locate, ``tik studio``, the sidecar) or added first; an automatic choice keeps a known
    studio's place and last_seen. A studio is added only after its folder opened and its uid
    was read, never per keystroke as TM4's recent commons list was."""

    entries: list[KnownStudio] = field(default_factory=list)
    path: Path | None = None

    @classmethod
    def load(cls, path: str | os.PathLike[str] | None = None) -> KnownStudios:
        target = Path(path) if path is not None else known_studios_path()
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        entries = []
        for raw in data.get("studios", []) if isinstance(data, dict) else []:
            if not isinstance(raw, dict) or not isinstance(raw.get("uid"), str):
                continue
            folders = raw.get("folders") if isinstance(raw.get("folders"), dict) else {}
            entries.append(
                KnownStudio(
                    raw["uid"],
                    str(raw.get("name") or ""),
                    {k: str(v) for k, v in folders.items() if k in SYSTEMS and v},
                    str(raw.get("last_seen") or ""),
                )
            )
        return cls(entries, target)

    def save(self) -> None:
        target = self.path or known_studios_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        # A temp file of its own: the hub, each DCC and tik save at the same time.
        tmp = target.with_name(f".{target.name}.{secrets.token_hex(6)}.tmp")
        doc = {"studios": [e.to_dict() for e in self.entries]}
        try:
            tmp.write_text(json.dumps(doc, indent=2), encoding="utf-8")
            os.replace(tmp, target)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise

    def find(self, uid: str) -> KnownStudio | None:
        return next((e for e in self.entries if e.uid == uid), None)

    def remember(self, studio: Studio, *, touch: bool = True) -> KnownStudio | None:
        """Add or refresh a studio that just opened (its uid read from its folder); it moves
        to the top. Nothing is saved for a folder that is not a studio.

        ``touch=False`` is for an automatic choice (:func:`choose_studio`): a known studio
        keeps its place and its ``last_seen``, and only a new studio or a changed name or
        folder is saved. Two engines choosing two studios in turn would otherwise reorder
        and rewrite studios.json on every choice, and each write clears the other engine's
        cached studio choice (keyed on the file's mtime)."""
        uid = studio.uid
        if not uid:
            return None
        before = [e.to_dict() for e in self.entries]
        known = self.find(uid)
        entry = known or KnownStudio(uid)
        entry.name = studio.name
        entry.folders[current_system()] = str(studio.folder)
        if touch or known is None:
            entry.last_seen = time.strftime("%Y-%m-%d %H:%M")
            self.entries = [entry] + [e for e in self.entries if e.uid != uid]
        if [e.to_dict() for e in self.entries] == before:
            # Nothing changed: studios.json keeps its mtime, so the engine's cached studio
            # choice (keyed on it) stays valid.
            return entry
        try:
            self.save()
        except OSError:
            pass  # a read-only home never stops opening a project
        return entry

    def forget(self, uid: str) -> bool:
        before = len(self.entries)
        self.entries = [e for e in self.entries if e.uid != uid]
        if len(self.entries) != before:
            self.save()
            return True
        return False


def _same_folder(a: str, b: str | os.PathLike[str]) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def is_default(entry: KnownStudio) -> bool:
    """Whether ``entry`` is in the studio folder this person's settings use on this machine."""
    default = studio_folder()
    return default is not None and bool(entry.folder()) and _same_folder(entry.folder(), default)


def forget_studio(uid: str) -> KnownStudio:
    """Take a studio off this machine's list (``studios.json``) and nothing else: its folder
    is not opened or changed. Opening one of its projects, or Locate studio, lists it again.
    The studio in use as the studio folder is refused (``WrongKind``): it would be back at
    once."""
    known = KnownStudios.load()
    entry = known.find(uid)
    if entry is None:
        raise StudioNotFound(f"this machine does not know a studio with the id {uid}")
    if is_default(entry):
        raise WrongKind(
            f"{entry.name} is your studio folder. Pick another one in Settings > User > "
            "General first, then forget it."
        )
    known.forget(uid)
    return entry


# A studio's projects (TM5-190) -------------------------------------------------------------
def project_rows(studio: Studio, *, released: bool = False) -> list[dict[str, Any]]:
    """The projects ``studio`` accepted and has not released (or, with ``released``, those it
    released), by name, as every client lists them. ``name`` and the folders are what they
    were when it accepted the project: no project folder is read."""
    rows = []
    for record in studio.released_projects() if released else studio.accepted_projects():
        roots = dict(record.body.get("roots") or {})
        rows.append(
            {
                "id": str(record.body.get("project_id") or ""),
                "name": str(record.body.get("name") or ""),
                "roots": roots,
                "folder": str(roots.get(current_system()) or ""),
                "accepted_at": record.created_at,
            }
        )
    return sorted(rows, key=lambda r: (r["name"].casefold(), r["id"]))


def release_effect(project: str, studio: str) -> str:
    """What releasing a project does, said before (the hub) and after (``tik``). The project's
    own ``studio`` annotation stays, so its people keep their names and the studio's other
    settings still apply (schema.md, The studio lock)."""
    return (
        f"The roles and access mode of {studio} stop applying to {project}. Anyone who can "
        "reach the project folder can then change everything in it, unless the project sets "
        f"its own access mode. No files are deleted, and it still uses the other settings of "
        f"{studio}. You can take it back later."
    )


def take_back(studio: Studio, project_id: str) -> None:
    """Undo a release (``Studio.take_back``), unless another studio this machine knows has
    accepted the project since: it would then have two (``WrongKind``)."""
    for entry in KnownStudios.load().entries:
        folder = entry.folder()
        if not folder or entry.uid == studio.uid:
            continue
        try:
            other = open_studio(folder, studio.principal, studio.host)
            other.expire()
            taken = other.acceptance(project_id) is not None
        except (OSError, TikError):
            continue  # out of reach: it cannot be asked
        if taken:
            raise WrongKind(
                f"{entry.name} has accepted this project since. Release it from {entry.name} first."
            )
    studio.take_back(project_id)


# Opening studios ---------------------------------------------------------------------------
_OPEN: dict[tuple[str, str, str], Studio] = {}
_OPEN_LOCK = threading.Lock()


def open_studio(folder: str | os.PathLike[str], principal: Principal, host: str) -> Studio:
    """One ``Studio`` per folder, person and host in this process, so its index is read once
    and caught up every few seconds rather than rebuilt for every project."""
    key = (os.path.normcase(os.path.abspath(str(folder))), principal.id, host)
    with _OPEN_LOCK:
        found = _OPEN.get(key)
        if found is None:
            found = _OPEN[key] = Studio(folder, principal, host=host)
        return found


def _uid_of(studio: Studio) -> str | None:
    try:
        return studio.uid
    except (OSError, TikError):
        return None


# Choosing ----------------------------------------------------------------------------------
@dataclass(frozen=True)
class StudioChoice:
    """Which studio a project uses, and why.

    ``why``: ``explicit`` (given to the engine), ``accepted`` (a known studio accepted the
    project), ``bound`` (the project's binding names it; the studio has not accepted it:
    *unconfirmed*), ``override`` (``TIK_STUDIO``), ``default`` (the user's studio folder) or
    ``none``. ``locked`` is the sentence the read-only project gives when its bound studio
    is unknown here; ``refused`` says why ``TIK_STUDIO`` was not used.
    """

    studio: Studio | None
    why: str
    binding: dict[str, Any] | None = None
    locked: str = ""
    refused: str = ""

    @property
    def accepted(self) -> bool:
        return self.why == "accepted"

    def to_dict(self) -> dict[str, Any]:
        return {
            "why": self.why,
            "binding": self.binding,
            "accepted": self.accepted,
            "locked": self.locked,
            "refused": self.refused,
            "text": self.text(),
        }

    def text(self) -> str:
        """One sentence: which studio applies and why (``tik studio show``)."""
        name = self.studio.name if self.studio is not None else ""
        if self.locked:
            return self.locked
        sentences = {
            "explicit": f"{name}: given to this engine.",
            "accepted": f"{name}: it accepted this project (the studio lock).",
            "bound": f"{name}: the project names it, but {name} has not accepted the "
            "project (unconfirmed): its people and roles do not apply.",
            "override": f"{name}: TIK_STUDIO names it for this process.",
            "default": f"{name}: your default studio (a personal project).",
            "none": "No studio: built-in settings.",
        }
        text = sentences.get(self.why, self.why)
        return f"{text} {self.refused}".strip()


def binding_for(studio: Studio) -> dict[str, Any]:
    """The project-side ``studio`` annotation for a studio: its uid, name and where it is."""
    uid = studio.uid
    if not uid:
        raise TikError(f"{studio.folder} has no studio uid yet")
    return {"uid": uid, "name": studio.name, "roots": {current_system(): str(studio.folder)}}


def _default_folder() -> str:
    return str(UserSettings.load().get("general", "studio_folder", "") or "").strip()


def choose_studio(
    project_id: str | None,
    binding: dict[str, Any] | None,
    principal: Principal,
    host: str,
    *,
    fresh: bool = False,
) -> StudioChoice:
    """The studio a project uses (see the module docstring). Reads only, except that a
    studio found through the binding's roots hint, or a known or default studio that
    accepted the project, joins (or refreshes) the known studios; ``TIK_STUDIO`` never does.
    The known studios are read again just before that save: the probes can take seconds,
    and another process (the hub's Locate studio, ``tik studio``) may add one meanwhile."""
    override = os.environ.get(STUDIO_ENV, "").strip()
    default = _default_folder()
    known = KnownStudios.load()
    saved = [default] + [e.folder() for e in known.entries]
    folders: list[str] = []
    for folder in [override] + saved:
        if folder and folder not in folders:
            folders.append(folder)

    def studio_at(folder: str) -> Studio:
        studio = open_studio(folder, principal, host)
        if fresh:
            studio.expire()
        return studio

    override_studio = studio_at(override) if override else None
    if project_id is not None:
        for folder in folders:
            studio = studio_at(folder)
            try:
                accepted = studio.acceptance(project_id) is not None
            except (OSError, TikError):
                accepted = False
            if accepted:
                if folder != override or folder in saved:
                    # TIK_STUDIO is process-only: its folder is never saved.
                    KnownStudios.load(known.path).remember(studio, touch=False)
                return StudioChoice(
                    studio, "accepted", binding, refused=_refused(override_studio, studio)
                )
    uid = (binding or {}).get("uid")
    if uid:
        for folder in folders:
            studio = studio_at(folder)
            if _uid_of(studio) == uid:
                return StudioChoice(
                    studio, "bound", binding, refused=_refused(override_studio, studio)
                )
        hints = [h for h in (binding or {}).get("roots", {}).values() if h]
        entry = known.find(uid)
        if entry is not None:
            hints += [f for f in entry.folders.values() if f]
        for folder in hints:
            try:
                if not Path(folder).is_dir():
                    continue
            except OSError:
                continue
            studio = studio_at(folder)
            if _uid_of(studio) == uid:
                KnownStudios.load(known.path).remember(studio, touch=False)
                return StudioChoice(
                    studio, "bound", binding, refused=_refused(override_studio, studio)
                )
        name = (binding or {}).get("name") or "its studio"
        seen = (binding or {}).get("roots", {}).get(current_system()) or next(iter(hints), "")
        where = f", last seen at {seen}" if seen else ""
        return StudioChoice(
            None,
            "none",
            binding,
            locked=f"Read-only: this project is bound to {name} ({short_uid(uid)}){where}, "
            "which this machine does not know. Locate studio to work on it.",
        )
    if override_studio is not None:
        return StudioChoice(override_studio, "override", binding)
    if default:
        return StudioChoice(studio_at(default), "default", binding)
    return StudioChoice(None, "none", binding)


def _refused(override: Studio | None, chosen: Studio) -> str:
    if override is None or override.folder == chosen.folder:
        return ""
    if _uid_of(override) == _uid_of(chosen):
        return ""
    return (
        f"TIK_STUDIO ({override.folder}) names another studio than the one this project "
        "is bound to, so it is not used here."
    )
