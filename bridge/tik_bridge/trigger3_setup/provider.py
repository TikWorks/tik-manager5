"""Tik Manager as a Trigger version control provider (TM4's ``plugins/tik_manager``).

Trigger asks its provider where the session sits (``context``: shown in its version
control panel, with whether it is the latest version), for a new version of the session,
to open a session and to show the hub. Its file fields hold **references** to Tik
Manager items rather than paths (``tik:`` is this provider's scheme)::

    tik:<publish_id>?via=live&role=weights      # follows the publish's LIVE
    tik:<publish_id>?via=promoted&role=weights  # follows its PROMOTED
    tik:<publish_id>?v=7&role=weights           # publish version v007
    tik:<work_id>?wv=12&role=weights            # work version v012 (fields Capture writes)

and the provider answers for them: ``resolve`` (the file for this machine, through
``Engine.resolve`` and ``Engine.locate``; a build never falls back to another path),
``describe`` and ``versions`` (a field's chip and menu), ``pick`` (the hub's picker,
published versions only unless the field is written), ``new_data_version``, ``new_work``
and ``new_work_from_file`` (a field's New Version and Save New Work, which may bring the
field's file in), and ``check`` and ``publish_data``
(Tik Publish publishes every work version a rig names before the rig). A data stream is
one work (DCC ``trigger3``), and each publish version of it holds one element whose role
is the data's kind (``weights``). Save New Work asks where the work goes in the hub's own
Save New Work dialog (``tik-hub --new-work``: Subproject, Task, Category, Name, Notes),
starting at the session's own category (the rig's); it never makes a category.
A stream's version is a **folder** holding the data file and whatever Trigger keeps
beside it (the weights payloads, the look's shader file, in a folder named after the data
file): one version, one hash, and a publish, a New Version and a copy carry it whole. A
reference resolves to the data file inside.

Better than TM4: every call works through a TM5 engine on the session's project (one per
project, kept), so nothing is re-initialised globally (TM4 re-initialised tik_manager4 for
Trigger before every call, inside a Maya that also runs Tik Manager's Maya integration);
the picker is the hub's generic one (``tik-hub --pick``, ``tik_bridge.picker``), which
never opens anything into the session; and ``is_latest`` is the session context's own
(``SessionContext.is_latest``), the same for every DCC. TM4 filed a data file as a work
found by its file name; here a stream is found by its reference.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from typing import Dict, List, Optional, Tuple

from tik_bridge import documents, icons, picker
from tik_bridge.handlers.trigger3 import Trigger3Handler
from tik_bridge.session import EngineUnavailable, Session, find_project_root, open_engine

__all__ = [
    "PROVIDER_NAME",
    "SCHEME",
    "context_for",
    "provider_class",
    "register",
]

PROVIDER_NAME = "tik_manager"
#: The reference scheme: ``tik:<id>?...``.
SCHEME = "tik"
#: The DCC of a data stream's work.
DATA_DCC = "trigger3"
#: A session file's own version (``rig_v003``), left out of the work name it suggests.
_UNVERSIONED = re.compile(r"_v\d+$")
#: A publish version's element when a reference names no role.
SNAPSHOT_ROLE = "snapshot"
_NEW = "New version from Trigger"
#: Tik Manager's icons by verb, from the one icon folder (``tik_bridge.icons``). Save New
#: Work has none of its own, as in TM4: the TIK logo already marks the row it sits on.
_VERB_ICONS = {
    "provider": icons.HUB,
    "new_version": icons.NEW_VERSION,
    "publish": icons.PUBLISH,
}
_ENGINES: Dict[str, object] = {}
#: A Tik tool's document kinds and the tool their works are of (``TOOL_SPECS``): each
#: version is the document's own file, written by the tool (``documents``).
DOCUMENT_DCCS = {"shape_author": "shape_author", "face_scheme": "face_designer"}
#: The element a document's own file is in its publish, where it is not the document's
#: kind (Shape Author's store publishes the working file as ``shapes``).
_DOCUMENT_ENTRY = {"shape_author": "shapes"}


def _tool_extensions(kind: str) -> tuple:
    """The extensions of a document kind a tool registered from outside declares
    (``dccs.register_tool``, a ``*.tiktool.json``); () for any other kind."""
    from tik_manager5.core import dccs

    spec = dccs.spec_for(dccs.document_kinds().get(kind or ""))
    return tuple(spec.extensions) if spec is not None else ()


def project_root(path: Optional[str]) -> Optional[str]:
    """The project ``path`` is in, else ``TIK_PROJECT_ROOT``'s, else the open DCC
    scene's (a Face Designer scheme or a Shape Author file made in an unsaved Trigger
    session belongs to the scene's project)."""
    return session_root(path) or find_project_root(scene_path()) or None


def session_root(path: Optional[str]) -> Optional[str]:
    """The project ``path`` is in, else ``TIK_PROJECT_ROOT``'s: what still holds when
    another scene is opened."""
    return find_project_root(path) or os.environ.get("TIK_PROJECT_ROOT") or None


def scene_path() -> str:
    """The open Maya scene's file, or ``""`` (no Maya, or an untitled scene)."""
    try:
        from maya import cmds
    except ImportError:
        return ""
    try:
        return str(cmds.file(query=True, sceneName=True) or "")
    except RuntimeError:
        return ""


#: Other projects' roots by project id, learnt when a field picks from one (``project=``).
_PROJECT_ROOTS: Dict[str, str] = {}


def _same_root(first: str, second: str) -> bool:
    return os.path.normcase(os.path.normpath(first)) == os.path.normcase(os.path.normpath(second))


def _candidate_roots(project_id: str) -> List[str]:
    """Where the project ``project_id`` may be: a root learnt from a pick, then the
    roots the hub knows (by id first, then its recent projects)."""
    roots = [_PROJECT_ROOTS[project_id]] if project_id in _PROJECT_ROOTS else []
    try:
        from tik_manager5_hub.settings import HubSettings
    except ImportError:
        return roots
    try:
        settings = HubSettings.load()
    except (OSError, ValueError):
        return roots
    roots += [root for root, known in settings.project_ids.items() if known == project_id]
    return roots + list(settings.recent_projects)


def engine_of_project(project_id: str):
    """The engine of the project ``project_id``, wherever this machine knows it, or None."""
    for root in _candidate_roots(project_id):
        try:
            engine = engine_for(root)
        except EngineUnavailable:
            continue
        if engine is not None and engine.ctx.project_id() == project_id:
            _PROJECT_ROOTS[project_id] = engine_root(engine)
            return engine
    return None


def engine_root(engine) -> str:
    """The root folder of the project ``engine`` has open."""
    for root, known in _ENGINES.items():
        if known is engine:
            return root
    return ""


def engine_for(path: Optional[str]):
    """The engine of the project ``path`` is in (one per project, kept), or None."""
    root = project_root(path)
    if not root:
        return None
    engine = _ENGINES.get(root)
    if engine is None:
        engine = _ENGINES[root] = open_engine(root)
    return engine


def session_for(path: Optional[str], handler: Trigger3Handler) -> Optional[Session]:
    """A Session on the project ``path`` is in."""
    engine = engine_for(path)
    return Session(engine, handler) if engine is not None else None


def context_for(session_path: str):
    """``(label, number, is_latest, detail)`` of a session file, or None when it is not
    a work version."""
    if not session_path:
        return None
    try:
        session = session_for(session_path, Trigger3Handler(session_path=session_path))
    except EngineUnavailable:
        return None
    ctx = session.context() if session is not None else None
    if ctx is None:
        return None
    task = ctx.path[-1] if ctx.path else ""
    return "%s / %s" % (task, ctx.work_name), ctx.number, ctx.is_latest, ctx.long_label


def scene_handler():
    """The handler of the application this runs in, for a work that is its scene (the
    model a tool made in Maya): Maya's."""
    from tik_bridge.handlers.maya import MayaHandler

    return MayaHandler()


def _placed(place: dict, name: str, notes: str = "") -> dict:
    """What the Save New Work dialog would answer for a ``place`` set beforehand
    (:meth:`place_slots`): nothing is asked."""
    return {
        "root": str(place.get("root") or ""),
        "category_id": str(place.get("category_id") or ""),
        "name": name.strip(),
        "notes": notes,
    }


def _latest_holding(engine, category_id: str, name: str, dcc: str, extensions):
    """The latest work version of the work ``name`` that is one of ``extensions`` (a
    folder: that holds such a file at its top), or None. A rig's session and its data
    streams of the same name are versions of one work, told apart by what they hold."""
    work = documents.find_work(engine, category_id, name, dcc)
    if work is None:
        return None
    wanted = {str(extension).lower() for extension in extensions}

    def holds(version) -> bool:
        if version.body.get("folder"):
            tops = [rel for rel in version.body.get("scene_files") or () if "/" not in rel]
            return any(os.path.splitext(rel)[1].lower() in wanted for rel in tops)
        return str(version.body.get("file_format") or "").lower() in wanted

    found = [v for v in engine.index.work_versions(work.id) if holds(v)]
    return max(found, key=_number) if found else None


def _kept_reason(engine, version) -> str:
    """Why ``version`` is not saved over, in a few words; ``""`` when it may be."""
    if not engine.increment_reason(version.id):
        return ""
    author = version.body.get("author")
    if not engine.principal.is_me(author):
        return "saved by %s" % author
    if engine.is_frozen(version.id):
        return "its publish holds no copy of it"
    return "it is on another machine"


def _to_overwrite(engine, place: Optional[dict], name: str, dcc: str, extensions):
    """The work version a ``place`` of ``over_latest`` has its verb save over, or None: the
    place asks for a next version, there is none yet, or the latest may not change."""
    if not (place or {}).get("over"):
        return None
    engine.refresh()  # someone else may have saved a later one
    version = _latest_holding(engine, str(place["category_id"]), name.strip(), dcc, extensions)
    if version is None or _kept_reason(engine, version):
        return None
    return version


def _pop_error(host, text: str, detail: str = "") -> None:
    host.feedback.pop_error("Tik Manager", text, detail)


class _Recorded:
    """A scene handler whose save writes nothing: the file is already where the work
    version keeps it (Trigger's Capture wrote it), so ``Engine.save`` only records its
    new hash."""

    def save(self, path: str) -> None:
        return None


class _CopiedFrom:
    """A scene handler whose save copies a published file over the work version."""

    def __init__(self, source) -> None:
        self.source = str(source)

    def save(self, path: str) -> None:
        if os.path.isdir(self.source):
            from tik_manager5.engine.protect import remove_tree

            if os.path.isdir(path):
                remove_tree(path)  # it may be a copy of a read-only package
            # copyfile, not copy2: a publish package is read-only (protect.py), and a
            # work version made from it is for Capture to write
            shutil.copytree(self.source, path, copy_function=shutil.copyfile)
        else:
            shutil.copyfile(self.source, path)


def _data_file(path, role: str, extensions) -> str:
    """The data file of a stream version: ``path`` itself, or for a folder the file at its
    top with one of the kind's ``extensions`` (else its only file)."""
    if not os.path.isdir(str(path)):
        return path
    files = sorted(
        name for name in os.listdir(str(path)) if os.path.isfile(os.path.join(str(path), name))
    )
    wanted = [name for name in files if os.path.splitext(name)[1].lower() in extensions]
    found = wanted or (files if len(files) == 1 else [])
    if not found:
        raise LookupError("%s holds no %s file" % (os.path.basename(str(path)), role or "data"))
    return type(path)(os.path.join(str(path), found[0]))


def _number(record) -> int:
    return int(record.body.get("number", 0) or 0)


def _ticket(reserved: dict):
    """The engine's ticket back from what :meth:`reserve_publish` gave."""
    from pathlib import Path

    from tik_manager5.engine.publishing import PublishTicket

    if not isinstance(reserved, dict) or reserved.get("format") != "tik-publish-reservation":
        raise ValueError("not a Tik Manager publish reservation: %r" % (reserved,))
    return PublishTicket(
        publish_id=str(reserved["publish_id"]),
        number=int(reserved["number"]),
        owner_token=str(reserved["owner_token"]),
        work_version_id=str(reserved["work_version_id"]),
        directory=Path(str(reserved["directory"])),
        rel_dir=str(reserved["rel_dir"]),
        mode=str(reserved.get("mode") or "direct"),
    )


def provider_class():
    """The provider class, built on Trigger's ``VersionControl``."""
    from tik.trigger.core.references import ItemRef, Resolved
    from tik.trigger.vcs import kinds
    from tik.trigger.vcs.provider import (
        PROJECT,
        PUBLISH,
        WORK,
        Context,
        ItemInfo,
        Managed,
        VersionControl,
    )

    def reference(item: str, role: str = "", **query) -> str:
        """``tik:<item>?role=<role>&<query>`` (role first, as Trigger's ``pinned`` keeps it)."""
        found = {"role": role} if role else {}
        found.update((k, str(v)) for k, v in query.items() if v is not None)
        return ItemRef(SCHEME, item, found).text()

    def _tag(ref) -> Dict[str, Optional[str]]:
        """The project a reference names (``project=<id>``), for the references made
        from it; nothing for the session's own project."""
        return {"project": ref.query.get("project") or None}

    class TikManagerProvider(VersionControl):
        """Works, work versions and publishes of a Tik Manager project."""

        label = "Tik Manager"
        icon = "tik_manager"
        scheme = SCHEME

        def verb_icon(self, verb: str):
            """Tik Manager's own icons (``tik_bridge.icons``): the TIK logo for the
            provider, New Version and Publish for those verbs."""
            from pathlib import Path

            name = _VERB_ICONS.get(verb)
            if not name:
                return None
            path = Path(icons.path(name))
            return path if path.is_file() else None

        def icon_path(self):
            return self.verb_icon("provider")

        def available(self) -> bool:
            try:
                import tik_manager5  # noqa: F401
            except ImportError:
                return False
            return True

        # -- the session ---------------------------------------------------------------

        def context(self, session_path: str):
            found = context_for(session_path)
            if found is None:
                return None
            label, number, is_latest, detail = found
            return Context(label=label, version=number, is_latest=is_latest, detail=detail)

        def browse(self, kind: str, extensions: list, mode: str) -> str:
            """A path, for Open: a session is opened, never kept as a reference."""
            from tik.trigger import vcs

            chosen = picker.pick(
                picker.home_project(vcs.host.session_path, scene_path()), kind, extensions
            )
            return str(chosen["path"]) if chosen else ""

        def new_version(self, host) -> str:
            session = session_for(host.session_path, Trigger3Handler(host))
            # A publish (opened read-only) makes the next version of its work too.
            if session is None or (
                session.context() is None and session._open_publish_version() is None
            ):
                _pop_error(
                    host,
                    "The session is not a Tik Manager work.",
                    "Save it as a new work from the Tik Manager hub first.",
                )
                return ""
            result = session.increment_version("Saved from Trigger")
            if not result.ok:
                _pop_error(host, result.message, "\n".join(result.details))
                return ""
            return str(host.session_path)

        def save(self, host) -> str:
            """Trigger's Save of a work: Tik Manager's Save over its work version, which
            re-records the file (so a publish never finds it changed behind Tik Manager's
            back); one that may not change (published, someone else's) is saved as the
            next version instead, as Save does in every DCC."""
            session = session_for(host.session_path, Trigger3Handler(host))
            if session is None or session.context() is None:
                _pop_error(
                    host,
                    "The session is not a Tik Manager work.",
                    "Save it as a new work from the Tik Manager hub first.",
                )
                return ""
            result = session.save("Saved from Trigger")
            if not result.ok:
                _pop_error(host, result.message, "\n".join(result.details))
                return ""
            return str(host.session_path)

        def save_new_work(self, host, place=None, name: str = "") -> str:
            """The session saved as v001 of a new work (or the next version of a work
            the artist picks), where the quick Save New Work says: it starts on the
            session's work, else the open scene's. With a ``place`` set beforehand
            (:meth:`place_slots`) nothing is asked: the work is ``name`` there."""
            if place is not None:
                home, chosen = str(place.get("root") or ""), _placed(place, name)
            else:
                home, ctx = self._home()
                # A plain session suggests its file's name; a work's own name would only
                # make its next version, which is New Version's.
                stem = os.path.splitext(os.path.basename(host.session_path or ""))[0]
                suggested = "" if ctx is not None else (_UNVERSIONED.sub("", stem) or "rig")
                chosen = picker.ask_new_work(
                    home,
                    DATA_DCC,
                    ctx.category_id if ctx is not None else "",
                    suggested,
                    file_format=".tr",
                )
            if not chosen:
                return ""
            root = str(chosen.get("root") or "") or home
            engine = engine_for(root)
            if engine is None:
                _pop_error(host, f"{root} is no Tik Manager project")
                return ""
            session = Session(engine, Trigger3Handler(host))
            over = _to_overwrite(engine, place, name, DATA_DCC, (".tr",))
            if over is not None:
                result = session.save_over(over.id)
            else:
                result = session.new_work(
                    str(chosen["category_id"]),
                    str(chosen.get("name") or "").strip(),
                    notes=str(chosen.get("notes") or "").strip(),
                    file_format=".tr",
                )
            if not result.ok:
                _pop_error(host, result.message, "\n".join(result.details))
                return ""
            return str(host.session_path)

        def open(self, host) -> str:
            picked = self.browse(kinds.SESSION, [".tr"], "open")
            if picked:
                host.open(picked)
            return picked

        def launch(self, host) -> None:
            from tik_bridge.trigger3_setup import launch

            launch.ATTACH.show_hub()

        def launch_document(self, kind: str, path, write, open_path=None, modified=None) -> None:
            """Tik Manager's main window attached to a tool's document of ``kind`` (a Face
            Designer scheme, a Shape Author working file, a registered tool's file), not to
            the Trigger session: its Save New Work and New Version have the tool write the
            document in its own format (``write(path) -> bool``), Load has the tool open a
            file (``open_path(path) -> bool``). ``path()`` is the document's file now."""
            from tik_bridge.trigger3_setup import document_launch

            handler, _extension = self._document(kind, write)
            source = document_launch.DocumentSource(path, write, open_path, modified)
            document_launch.launch_document(kind, handler.name, handler.formats, source)

        # -- what a reference names ----------------------------------------------------

        def _engine(self, ref=None):
            """The session's project's engine; for a reference into another project
            (``project=<id>``, picked from there), that project's."""
            from tik.trigger import vcs

            engine = engine_for(vcs.host.session_path)
            other = str(ref.query.get("project") or "") if ref is not None else ""
            if other and (engine is None or engine.ctx.project_id() != other):
                engine = engine_of_project(other)
                if engine is None:
                    raise LookupError(
                        "%s is in another Tik Manager project (%s) this machine does not "
                        "know: open that project once in Tik Manager" % (ref.text(), other)
                    )
            if engine is None:
                raise LookupError(
                    "the session is not in a Tik Manager project (save it in one, or set "
                    "TIK_PROJECT_ROOT)"
                )
            engine.refresh()
            return engine

        @staticmethod
        def _location(engine, work) -> str:
            """Where ``work`` is in its project, its folders by label
            (``ASSETS/characters/elfMale/face/Model``), led by the project's name
            when it is not the session's (a reference with ``project=``)."""
            from tik.trigger import vcs

            above = engine.index.ancestors(work.id)
            names = [engine.label(r.id) for r in reversed(above) if r.kind != "project"]
            where = "/".join(names)
            home = engine_for(vcs.host.session_path)
            if home is None or home.ctx.project_id() != engine.ctx.project_id():
                project = next((r for r in above if r.kind == "project"), None)
                if project is not None:
                    where = f"{engine.label(project.id)}: {where}"
            return where

        def _streams(self, engine, ref) -> Tuple[object, Optional[object]]:
            """``(work, publish or None)`` of the stream ``ref`` names."""
            record = engine.get(ref.item)
            if record.kind == "work":
                return record, engine.publish_of(record.id)
            if record.kind == "publish":
                return engine.get(record.parent_id), record
            raise LookupError("%s is a %s, not a work or a publish" % (ref.item, record.kind))

        def _work_version(self, engine, ref):
            work, _publish = self._streams(engine, ref)
            for version in engine.index.work_versions(work.id):
                if _number(version) == ref.work_version:
                    return work, version
            raise LookupError(
                "%s has no work version v%03d" % (engine.label(work.id), ref.work_version)
            )

        def _publish_version(self, engine, ref):
            work, publish = self._streams(engine, ref)
            if publish is None:
                raise LookupError("%s is not published yet" % engine.label(work.id))
            via = ref.via or "live"
            found = engine.resolve(publish.id, ref.version, via=via, refresh=False)
            if found is None:
                raise LookupError("%s has no %s publish version" % (engine.label(work.id), via))
            return publish, found

        def _role(self, version, ref) -> Optional[str]:
            """The element ``ref`` reads: its role, when the version has one of that role;
            else the version's entry."""
            roles = [str(e.get("role") or "") for e in version.body.get("elements") or ()]
            return ref.role if ref.role and ref.role in roles else None

        def resolve(self, ref):
            engine = self._engine(ref)
            if ref.work_version is not None:
                _work, version = self._work_version(engine, ref)
                where = engine.locate(version.id)
            else:
                _publish, version = self._publish_version(engine, ref)
                where = engine.locate(version.id, self._role(version, ref))
            if where.path is None:
                raise LookupError(where.reason)
            piece = str(ref.query.get("piece") or "")
            if piece and ref.work_version is None:
                path = self._piece_file(version, ref, piece, where.path)
            else:
                extensions = tuple(
                    e.lower() for e in kinds.EXTENSIONS.get(ref.role) or _tool_extensions(ref.role)
                )
                path = _data_file(where.path, ref.role, extensions)
            info = self.describe(ref)
            return Resolved(path, info.log_line() if info is not None else "")

        @staticmethod
        def _piece_file(version, ref, piece: str, folder):
            """The file of the piece ``piece`` in the bundle element ``ref`` reads, in
            ``version`` (a mesh's Shape Joints in a rig's Rig Extras)."""
            for element in version.body.get("elements") or ():
                if str(element.get("role") or "") != ref.role:
                    continue
                pieces = element.get("pieces") or {}
                if piece not in pieces:
                    break
                found = os.path.join(str(folder), *str(pieces[piece]["path"]).split("/"))
                if not os.path.isfile(found):
                    raise LookupError("%s is missing on disk" % found)
                return type(folder)(found)
            raise LookupError(
                "publish v%03d has no piece %s in its %s" % (_number(version), piece, ref.role)
            )

        def describe(self, ref):
            engine = self._engine(ref)
            work, publish = self._streams(engine, ref)
            label = engine.label(work.id)
            if ref.work_version is not None:
                _work, version = self._work_version(engine, ref)
                latest = engine.latest_work_version(work.id)
                return ItemInfo(
                    label,
                    kind=ref.role,
                    policy="work",
                    number=_number(version),
                    newest=_number(latest) if latest is not None else None,
                    read_only=False,
                    ref=ref.text(),
                    location=self._location(engine, work),
                )
            _publish, version = self._publish_version(engine, ref)
            newest = engine.resolve(publish.id, via="live", refresh=False)
            return ItemInfo(
                label,
                kind=ref.role,
                policy=ref.policy or "live",
                number=_number(version),
                newest=_number(newest) if newest is not None else None,
                read_only=True,
                ref=ref.text(),
                location=self._location(engine, work),
            )

        def versions(self, ref, writable: bool = False) -> list:
            engine = self._engine(ref)
            work, publish = self._streams(engine, ref)
            label = engine.label(work.id)
            role = ref.role
            out: List[object] = []
            if publish is not None:
                for via in ("live", "promoted"):
                    pointed = engine.resolve(publish.id, via=via, refresh=False)
                    if pointed is not None:
                        out.append(
                            ItemInfo(
                                label,
                                kind=role,
                                policy=via,
                                number=_number(pointed),
                                ref=reference(publish.id, role, via=via, **_tag(ref)),
                            )
                        )
                published = [
                    v
                    for v in engine.index.publish_versions(publish.id)
                    if not engine.is_deleted(v.id) and engine.omitted(v.id) is None
                ]
                for version in sorted(published, key=_number, reverse=True):
                    out.append(
                        ItemInfo(
                            label,
                            kind=role,
                            policy="pinned",
                            number=_number(version),
                            ref=reference(publish.id, role, v=_number(version), **_tag(ref)),
                        )
                    )
            if writable:
                listed = [
                    v for v in engine.index.work_versions(work.id) if engine.omitted(v.id) is None
                ]
                for version in sorted(listed, key=_number, reverse=True):
                    out.append(
                        ItemInfo(
                            label,
                            kind=role,
                            policy="work",
                            number=_number(version),
                            read_only=False,
                            ref=reference(work.id, role, wv=_number(version), **_tag(ref)),
                        )
                    )
            return out

        def pick(
            self, kind: str, extensions: list, writable: bool, current: str = "", roles=()
        ) -> str:
            """TM5's picker, filtered to ``kind``'s ``extensions`` (published versions
            only unless ``writable``), starting on and marking ``current``, the
            reference the field holds. A version from another project than the
            session's keeps that project in its reference (``project=<id>``).
            ``roles`` offers the publishes' elements of those roles only (Shape
            Author's ``joints``); the reference names the element's role."""
            from tik.trigger import vcs

            home = picker.home_project(vcs.host.session_path, scene_path())
            chosen = picker.pick(
                home,
                kind,
                extensions,
                published_only=not writable,
                current=self._held(current),
                roles=list(roles),
            )
            if not chosen:
                return ""
            where = str(chosen.get("project_root") or "")
            tag = {}
            session_home = project_root(vcs.host.session_path)
            if (
                where
                and chosen.get("project_id")
                and not (session_home and _same_root(where, session_home))
            ):
                # Another project than the session's, or no session project: the
                # reference says which project, so it resolves without a session.
                tag = {"project": str(chosen["project_id"])}
                _PROJECT_ROOTS[tag["project"]] = where
            if chosen.get("kind") == "work_version":
                return reference(str(chosen["work_id"]), kind, wv=int(chosen["number"]), **tag)
            role = str(chosen.get("role") or "") or kind
            # One piece of a bundle (a mesh's Shape Joints): the reference names it.
            tag["piece"] = str(chosen.get("piece") or "") or None
            if chosen.get("kind") == "publish":
                return reference(str(chosen["publish_id"]), role, via=chosen.get("via"), **tag)
            return reference(str(chosen["publish_id"]), role, v=int(chosen["number"]), **tag)

        def _held(self, current: str) -> Optional[Dict[str, object]]:
            """What the picker matches the field's reference by: ``work_id``, ``kind``
            (as ``pick.candidates`` names it), ``number``, ``via``; None for anything
            else (a path, another provider's reference, one that does not resolve)."""
            from tik.trigger.core import references

            from tik_manager5.core.errors import TikError

            if not current or not references.is_reference(current):
                return None
            ref = references.parse(current)
            if ref.scheme != SCHEME:
                return None
            try:
                engine = self._engine(ref)
                work, _publish = self._streams(engine, ref)
            except (LookupError, EngineUnavailable, TikError):
                return None  # a stale reference only loses the marker
            if ref.work_version is not None:
                return {"work_id": work.id, "kind": "work_version", "number": ref.work_version}
            # One piece of a bundle (a mesh's Shape Joints) is marked as that piece.
            piece = {"piece": str(ref.query["piece"])} if ref.query.get("piece") else {}
            if ref.version is not None:
                return {
                    "work_id": work.id,
                    "kind": "publish_version",
                    "number": ref.version,
                    **piece,
                }
            return {"work_id": work.id, "kind": "publish", "via": ref.via or "live", **piece}

        # -- making versions -----------------------------------------------------------

        def new_data_version(self, ref) -> str:
            """The next work version of the stream, a copy of what ``ref`` names: a work
            version's file as it is, or a publish version's element as it was published
            (the work version it came from may have changed since)."""
            engine = self._engine(ref)
            if ref.work_version is not None:
                work, version = self._work_version(engine, ref)
                return reference(
                    work.id,
                    ref.role,
                    wv=_number(engine.continue_from(version.id, _NEW)),
                    **_tag(ref),
                )
            _publish, published = self._publish_version(engine, ref)
            where = engine.locate(published.id, self._role(published, ref))
            if where.path is None:
                raise LookupError(where.reason)
            source = engine.get(str(published.body.get("work_version_id") or ""))
            made = engine.continue_from(source.id, _NEW)
            engine.save(made.id, _CopiedFrom(where.path))
            return reference(source.parent_id, ref.role, wv=_number(made), **_tag(ref))

        def new_work(self, kind: str, name: str) -> str:
            """Save New Work: a new data stream where the artist says (the hub's Save New
            Work dialog, ``name`` suggested), a work whose v001 is a folder holding an
            empty file of the kind for Capture to write (Trigger reads an empty file as
            nothing captured yet). A name the category already has is the next work
            version of that work. ``""`` when cancelled."""
            extension = (kinds.EXTENSIONS.get(kind) or _tool_extensions(kind) or (".dat",))[0]

            def fill(folder: str) -> None:
                open(os.path.join(folder, (kind or "data") + extension), "wb").close()

            return self._new_stream(kind, name, fill, "New %s from Trigger" % (kind or "data"))

        def new_work_from_file(
            self, kind: str, name: str, path, beside=None, place=None, also=()
        ) -> str:
            """Save New Work over a plain file: as :meth:`new_work`, but v001 is the file
            at ``path``, keeping its name, with ``beside`` (the folder the action keeps
            next to it: the weights payloads) as the folder named after it, and the
            files of ``also`` (an animation's clip) next to it under their own names.
            With a ``place`` set beforehand (:meth:`place_slots`) nothing is asked."""
            source = str(path)
            others = [str(other) for other in also]
            if place is not None and engine_for(str(place.get("root") or "")) is None:
                raise LookupError("%s is no Tik Manager project" % place.get("root"))
            for needed in [source] + others:
                if not os.path.isfile(needed):
                    raise LookupError("there is no file at %s" % needed)

            def fill(folder: str) -> None:
                target = os.path.join(folder, os.path.basename(source))
                shutil.copyfile(source, target)
                if beside is not None and os.path.isdir(str(beside)):
                    shutil.copytree(str(beside), os.path.splitext(target)[0])
                for other in others:
                    shutil.copyfile(other, os.path.join(folder, os.path.basename(other)))

            return self._new_stream(
                kind, name, fill, "%s from Trigger" % os.path.basename(source), place
            )

        def _home(self):
            """``(root, context or None)`` of where a new stream starts: the Trigger
            session's work, else the open scene's (the asset task's rig category, when
            the scene is the rig's work); with no work, the project
            :func:`picker.home_project` says (``""`` when none is known: the dialog asks
            for one). Never refuses."""
            from tik.trigger import vcs

            fallback = None
            for path in (vcs.host.session_path, scene_path()):
                if not path:
                    continue
                session = session_for(path, Trigger3Handler(session_path=path))
                if session is None:
                    continue
                ctx = session.context()
                if ctx is not None:
                    return str(session.engine.project_root), ctx
                fallback = fallback or str(session.engine.project_root)
            if fallback:
                return fallback, None
            return picker.home_project(vcs.host.session_path, scene_path()), None

        def manages(self, path: str, kind: str = ""):
            """What ``path`` is in its Tik Manager project (``Engine.item_at``): a work
            version's file, a publish's, or only inside the project; None outside."""

            if not find_project_root(path):
                return None
            engine = engine_for(path)
            if engine is None:
                return None
            found = engine.item_at(path)
            if found is None:
                return None
            if found["kind"] == "project":
                return Managed(PROJECT)
            role = kind or kinds.kind_for([os.path.splitext(path)[1]])
            tag = self._project_tag(engine)
            label = engine.label(found["work_id"])
            number = int(found["number"])
            if found["kind"] == "publish_version":
                return Managed(
                    PUBLISH,
                    reference(found["publish_id"], role, v=number, **tag),
                    label,
                    frozen=True,
                    status=f"Tik Manager publish: {label} v{number:03d}, read-only",
                )
            frozen = bool(found["frozen"])
            published = bool(found.get("published"))
            said = ", published" if published else ""
            return Managed(
                WORK,
                reference(found["work_id"], role, wv=number, **tag),
                label,
                frozen=frozen,
                published=published,
                status=f"Tik Manager work: {label} v{number:03d}{said}",
            )

        def _project_tag(self, engine) -> Dict[str, str]:
            """``{"project": <id>}`` when a reference into ``engine``'s project would not
            resolve from the session alone: the session is in another project, or in
            none (a designer or Shape Author used without a saved Trigger session). The
            open scene does not count: a rig is built from the reference in a new one."""
            from tik.trigger import vcs

            root = engine_root(engine) or str(engine.project_root)
            home = session_root(vcs.host.session_path)
            if home and _same_root(home, root):
                return {}
            project_id = engine.ctx.project_id()
            _PROJECT_ROOTS[project_id] = root
            return {"project": project_id}

        def _document(self, kind: str, write):
            from tik_manager5.core import dccs

            dcc = DOCUMENT_DCCS.get(kind) or dccs.document_kinds().get(kind)
            if dcc is None:
                raise LookupError("%s is not a document Tik Manager keeps as files" % kind)
            formats = kinds.EXTENSIONS.get(kind) or _tool_extensions(kind)
            return documents.DocumentHandler(dcc, formats, write), (formats or ("",))[0]

        def new_document_work(self, kind: str, name: str, write, place=None) -> str:
            """Save New Work for a tool's document (Shape Author's working file, a Face
            Designer scheme): an ordinary work of the tool, its version one file of the
            document's format that ``write(path)`` saves while the version is made.
            Where it goes is the quick Save New Work's answer; a name the category has
            for this tool is that work's next version. Its reference, ``""`` when
            cancelled. With a ``place`` set beforehand (:meth:`place_slots`) nothing is
            asked."""
            handler, extension = self._document(kind, write)
            if place is not None:
                home, chosen = str(place.get("root") or ""), _placed(place, name)
            else:
                home, ctx = self._home()
                chosen = picker.ask_new_work(
                    home,
                    handler.name,
                    ctx.category_id if ctx is not None else "",
                    name.strip(),
                    file_format=extension,
                )
            if not chosen:
                return ""
            root = str(chosen.get("root") or "") or home
            engine = engine_for(root)
            if engine is None:
                raise LookupError("%s is no Tik Manager project" % root)
            over = _to_overwrite(engine, place, name, handler.name, handler.formats)
            if over is not None:
                record = engine.save(over.id, handler)
                return reference(
                    record.parent_id, kind, wv=_number(record), **self._project_tag(engine)
                )
            category_id = str(chosen["category_id"])
            work_name = str(chosen.get("name") or "").strip()
            work = documents.find_work(engine, category_id, work_name, handler.name)
            if work is None:
                work = engine.create_work(category_id, work_name, handler.name)
            record = engine.new_work_version(
                work.id,
                handler,
                str(chosen.get("notes") or "").strip(),
                file_format=extension,
            )
            return reference(work.id, kind, wv=_number(record), **self._project_tag(engine))

        def new_document_version(self, ref, write) -> str:
            """The next version of the document's work, the file ``write(path)`` saves;
            its reference. ``ref`` may name a publish version (the document opened
            read-only from it): the next version of the work it was published from,
            derived from that publish (Arda: New Version works on a publish too)."""
            handler, extension = self._document(ref.role, write)
            engine = self._engine(ref)
            source = None
            if ref.work_version is None and ref.version is not None:
                _publish, published = self._publish_version(engine, ref)
                version = engine.get(str(published.body.get("work_version_id") or ""))
                work = engine.get(version.parent_id or "")
                source = published.id
            else:
                work, version = self._work_version(engine, ref)
            record = engine.new_work_version(
                work.id,
                handler,
                "",
                derived_from=version.id,
                file_format=extension,
                from_publish_version=source,
            )
            return reference(work.id, ref.role, wv=_number(record), **self._project_tag(engine))

        def _new_stream(self, kind: str, name: str, fill, notes: str, place=None) -> str:
            """A work where the Save New Work dialog says (or at ``place``, set
            beforehand), whose v001 is a folder ``fill`` writes. The dialog offers the
            project's categories: none is ever made here."""

            if place is not None:
                home, chosen = str(place.get("root") or ""), _placed(place, name)
            else:
                home, ctx = self._home()
                chosen = picker.ask_new_work(
                    home,
                    DATA_DCC,
                    ctx.category_id if ctx is not None else "",
                    name.strip(),
                    file_format="",  # a data stream's version is a folder
                )
            if not chosen:
                return ""
            root = str(chosen.get("root") or "") or home
            engine = engine_for(root)
            if engine is None:
                raise LookupError("%s is no Tik Manager project" % root)
            # Another project than the session's (or no session project): the reference
            # says which project, as a pick from there does.
            tag = self._project_tag(engine)
            work_name = str(chosen.get("name") or "").strip()
            scratch = tempfile.mkdtemp(prefix="tik_trigger_")
            try:
                folder = os.path.join(scratch, work_name or kind or "data")
                os.makedirs(folder)
                fill(folder)
                extensions = kinds.EXTENSIONS.get(kind) or _tool_extensions(kind)
                over = _to_overwrite(engine, place, name, DATA_DCC, extensions)
                if over is not None:
                    engine.save(over.id, _CopiedFrom(folder))
                    return reference(over.parent_id, kind, wv=_number(over), **tag)
                work, version, _created = engine.create_work_from_file(
                    str(chosen["category_id"]),
                    work_name,
                    folder,
                    dcc=DATA_DCC,
                    notes=str(chosen.get("notes") or "").strip() or notes,
                )
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
            return reference(work.id, kind, wv=_number(version), **tag)

        # -- several works set at once -------------------------------------------------

        def _slot_work(self, kind: str) -> Tuple[str, tuple]:
            """``(application, formats)`` of the work a slot of ``kind`` becomes, what is
            written first: a session is Trigger's, a model the scene of the application
            this runs in, a document its tool's."""
            if kind == kinds.SESSION:
                return DATA_DCC, (".tr",)
            if kind in DOCUMENT_DCCS or _tool_extensions(kind):
                handler, extension = self._document(kind, None)
                return handler.name, handler.formats or (extension,)
            handler = scene_handler()
            return handler.name, tuple(handler.formats)

        def place_slots(self, tool: str, slots: list, name: str = "") -> dict:
            """Where each of ``tool``'s ``slots`` (``{"key", "label", "kind"}``) goes,
            asked once in the hub's slots window before the tool starts:
            ``{"root", "name", "places": {key: place}}``, a place what the ``place=`` of
            the saving verbs takes; ``{}`` when cancelled. It writes nothing and never
            makes or chooses a category."""
            home, _ctx = self._home()
            asked = []
            for slot in slots:
                dcc, formats = self._slot_work(str(slot.get("kind") or ""))
                asked.append(
                    {
                        "key": slot["key"],
                        "label": str(slot.get("label") or slot["key"]),
                        "dcc": dcc,
                        "file_format": formats[0],
                    }
                )
            answer = picker.ask_slots(home, tool, asked, name)
            if not answer:
                return {}
            root = str(answer.get("root") or "") or home
            return {
                "root": root,
                "name": str(answer.get("name") or "").strip(),
                "places": {
                    key: dict(place, root=root)
                    for key, place in (answer.get("places") or {}).items()
                },
            }

        def works_there(self, places: dict, slots: list) -> list:
            """The slots (``{"key", "kind", "name"}``) whose work is at its place already:
            ``{"key", "label", "keeps"}``, the label its latest work version
            (``anna_Rig_anna v002``) and ``keeps`` why that one is not saved over."""
            out = []
            for slot in slots:
                place = places.get(slot["key"])
                if not place:
                    continue
                engine = engine_for(str(place.get("root") or ""))
                if engine is None:
                    raise LookupError("%s is no Tik Manager project" % place.get("root"))
                engine.refresh()
                dcc, formats = self._slot_work(str(slot.get("kind") or ""))
                version = _latest_holding(
                    engine, str(place["category_id"]), str(slot["name"]), dcc, formats
                )
                if version is None:
                    continue
                label = "%s v%03d" % (engine.label(version.parent_id), _number(version))
                out.append(
                    {"key": slot["key"], "label": label, "keeps": _kept_reason(engine, version)}
                )
            return out

        def over_latest(self, places: dict) -> dict:
            """``places`` whose verbs save over the latest work version of what is there,
            as Save does (decision 0018), where they make the next one otherwise. What is
            published from it is a new publish version all the same."""
            return {key: dict(place, over=True) for key, place in places.items()}

        def _scene_session(self, root: str) -> Session:
            engine = engine_for(root)
            if engine is None:
                raise LookupError("%s is no Tik Manager project" % (root or "This scene"))
            return Session(engine, scene_handler())

        def new_scene_work(self, place: dict, name: str, notes: str = "") -> str:
            """The open scene saved as work ``name`` at ``place`` (:meth:`place_slots`), as
            the application's own Save New Work does; its reference. Raises LookupError
            with Tik Manager's sentence when it is refused."""
            session = self._scene_session(str(place.get("root") or ""))
            handler = session.handler
            over = _to_overwrite(session.engine, place, name, handler.name, handler.formats)
            if over is not None:
                result = session.save_over(over.id)
            else:
                result = session.new_work(
                    str(place.get("category_id") or ""), name.strip(), notes=notes
                )
            if not result.ok:
                raise LookupError("\n".join([result.message, *result.details]))
            record = result.work_version
            return reference(
                record.parent_id, wv=_number(record), **self._project_tag(session.engine)
            )

        def publish_scene(self, notes: str = "") -> str:
            """The open scene's work version published as its category says (its checks
            and its elements); the reference of what was published, following its LIVE.
            Raises LookupError with Tik Manager's sentence when it is refused (a scene
            that is no work, a check that failed)."""
            handler = scene_handler()
            root = project_root(handler.current_scene()) or picker.home_project()
            session = self._scene_session(root)
            result = session.publish(notes)
            if not result.ok:
                raise LookupError("\n".join([result.message, *result.details]))
            published = result.publish_version
            return reference(
                published.parent_id,
                str(published.body.get("entry") or ""),
                via="live",
                **self._project_tag(session.engine),
            )

        # -- publishing data -----------------------------------------------------------

        def check(self, ref) -> str:
            """A work version whose file changed and that may not change (someone else's,
            or the only copy of what was published) cannot be published: its record says
            otherwise."""
            if ref.work_version is None:
                return ""
            engine = self._engine(ref)
            _work, version = self._work_version(engine, ref)
            if engine.locate(version.id).path is None:
                return engine.locate(version.id).reason
            if not engine.scene_changed(version.id):
                return ""
            if engine.is_frozen(version.id):
                why = "its publish holds no copy of it"
            elif not engine.principal.is_me(version.body.get("author")):
                why = "it is %s's" % version.body.get("author")
            else:
                return ""
            return (
                "wv%03d changed after it was saved, and %s: make a New Version of the field "
                "and capture again" % (_number(version), why)
            )

        def publish_data(self, ref, notes: str, again: bool = False) -> str:
            """Publish the work version (its file as Capture left it: the new hash is
            recorded first); an unchanged one keeps the publish version it has, unless
            ``again`` (an artist's own Publish: a new publish version every time, as in
            every DCC)."""
            engine = self._engine(ref)
            _work, version = self._work_version(engine, ref)
            role = ref.role or SNAPSHOT_ROLE
            changed = engine.scene_changed(version.id)
            done = engine.publishes_as_saved(version.id)
            if done and not changed and not again:
                newest = max(done, key=_number)
                return reference(newest.parent_id, ref.role, v=_number(newest), **_tag(ref))
            if changed:
                engine.save(version.id, _Recorded())
            published = engine.publish_snapshot(
                version.id, notes or "Published from Trigger", role=role
            )
            return reference(published.parent_id, ref.role, v=_number(published), **_tag(ref))

        def publish_elements(
            self, ref, elements, entry: str, notes: str, reserved: Optional[dict] = None
        ) -> str:
            """One publish of the work version ``ref`` names carrying ``elements``,
            ``[(role, path)]``, each file copied in (Shape Author's working file and its
            pack) and each folder as a bundle, its files the pieces; ``entry`` is the role
            a reference without one reads. The work version's file is recorded first, as
            :meth:`publish_data` does.

            ``reserved``: a number :meth:`reserve_publish` took for this work version;
            the publish takes that number. It stays taken if the publish fails, for a
            second try."""
            engine = self._engine(ref)
            _work, version = self._work_version(engine, ref)
            ticket = _ticket(reserved) if reserved is not None else None
            if ticket is not None and ticket.work_version_id != version.id:
                raise ValueError(
                    "v%03d was reserved for another work version than %s"
                    % (ticket.number, ref.text())
                )
            if engine.scene_changed(version.id):
                engine.save(version.id, _Recorded())

            def extract(directory):
                out = []
                for role, path in elements:
                    target = os.path.join(str(directory), os.path.basename(str(path)))
                    if os.path.isdir(str(path)):
                        shutil.copytree(str(path), target)
                    else:
                        shutil.copy2(str(path), target)
                    out.append((role, target))
                return out

            said = notes or "Published from Trigger"
            if ticket is None:
                published = engine.publish(version.id, extract, entry, notes=said)
            else:
                published = engine.commit_publish(
                    ticket, extract(ticket.directory), entry, notes=said
                )
            return reference(published.parent_id, entry, v=_number(published), **_tag(ref))

        def publish_snapshot(self, place: dict, name: str, path, notes: str = "") -> str:
            """A file published as it is (Tik Manager's Direct Publish) as ``name`` at
            ``place`` (:meth:`place_slots`); the reference of the publish, following its
            LIVE. Tik Manager names the published file, so a reader resolves the
            reference and never goes by the file's old name. Nothing is asked. Raises
            LookupError with Tik Manager's sentence when it is refused."""
            from tik_manager5.core.errors import TikError
            from tik_manager5.engine.works import dcc_for_file

            source = str(path)
            engine = engine_for(str(place.get("root") or ""))
            if engine is None:
                raise LookupError("%s is no Tik Manager project" % place.get("root"))
            if not os.path.isfile(source):
                raise LookupError("there is no file at %s" % source)
            said = notes.strip() or "%s from Trigger" % os.path.basename(source)
            try:
                extension = os.path.splitext(source)[1]
                over = _to_overwrite(engine, place, name, dcc_for_file(source), (extension,))
                if over is not None:
                    engine.save(over.id, _CopiedFrom(source))
                    engine.publish_snapshot(over.id, said)
                    work_id = over.parent_id
                else:
                    work, _version, _published = engine.direct_publish(
                        str(place.get("category_id") or ""), name.strip(), source, said
                    )
                    work_id = work.id
            except (ValueError, OSError, TikError) as error:
                raise LookupError(str(error) or type(error).__name__) from error
            publish = engine.publish_of(work_id)
            return reference(publish.id, "snapshot", via="live", **self._project_tag(engine))

        def publish_document(self, ref, extras=None, notes: str = "") -> str:
            """One publish of a document's work version (:meth:`new_document_work`), with
            ``extras`` (``{element: file or folder}``, each copied in: Shape Author's pack
            beside its working file) as elements of the same publish; the reference of the
            publish, following its LIVE. A reader names the element it wants as the
            reference's role."""
            engine = self._engine(ref)
            work, version = self._work_version(engine, ref)
            role = _DOCUMENT_ENTRY.get(ref.role, ref.role)
            if extras:
                where = engine.locate(version.id)
                if where.path is None:
                    raise LookupError(where.reason)
                elements = [(role, str(where.path))]
                elements += [(str(key), str(path)) for key, path in extras.items()]
                self.publish_elements(ref, elements, role, notes)
            else:
                self.publish_data(ref, notes, again=True)
            publish = engine.publish_of(work.id)
            return reference(publish.id, ref.role, via="live", **self._project_tag(engine))

        def reserve_publish(self, ref) -> dict:
            """Take the next publish version number of the work version ``ref`` names
            now, for a publish made later (the result of a long job): nobody else gets
            it, and the hub shows it as claimed until :meth:`publish_elements` uses it
            or :meth:`release_publish` gives it up. A dict to keep as it is (JSON), its
            ``label`` the number as an artist reads it."""
            engine = self._engine(ref)
            work, version = self._work_version(engine, ref)
            ticket = engine.prepare_publish(version.id)
            return {
                "format": "tik-publish-reservation",
                "ref": ref.text(),
                "label": "%s v%03d" % (engine.label(work.id), ticket.number),
                "publish_id": ticket.publish_id,
                "number": ticket.number,
                "owner_token": ticket.owner_token,
                "work_version_id": ticket.work_version_id,
                "directory": str(ticket.directory),
                "rel_dir": ticket.rel_dir,
                "mode": ticket.mode,
            }

        def release_publish(self, reserved: dict, reason: str = "") -> None:
            """Give up a number :meth:`reserve_publish` took (the job failed or was
            cancelled): the hub shows it as abandoned at once. A number is never used
            again."""
            from tik.trigger.core import references

            engine = self._engine(references.parse(str(reserved["ref"])))
            engine.abandon_publish(_ticket(reserved), reason)

        def input_ids(self, values) -> List[str]:
            """The publish version ids of pinned references (a publish's inputs)."""
            from tik.trigger.core import references

            found: List[str] = []
            for value in values:
                if not references.is_reference(value):
                    continue
                ref = references.parse(value)
                if ref.scheme != SCHEME or ref.work_version is not None:
                    continue
                engine = self._engine(ref)
                _publish, version = self._publish_version(engine, ref)
                if version.id not in found:
                    found.append(version.id)
            return found

    return TikManagerProvider


_CLASS = None


def provider():
    """A provider instance (the registered class, made once)."""
    global _CLASS
    if _CLASS is None:
        _CLASS = provider_class()
        _CLASS.name = PROVIDER_NAME
    return _CLASS()


def register():
    """Register the provider with Trigger (the installed plugin file calls this)."""
    global _CLASS
    from tik.trigger.vcs import register_provider

    _CLASS = register_provider(PROVIDER_NAME)(provider_class())
    return _CLASS
