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
import shutil
import tempfile
from typing import Dict, List, Optional, Tuple

from tik_bridge import picker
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
#: A publish version's element when a reference names no role.
SNAPSHOT_ROLE = "snapshot"
_NEW = "New version from Trigger"
#: Tik Manager's shelf icons (TM4's official ones), shared with the Maya setup. Save New
#: Work has none of its own, as in TM4: the TIK logo already marks the row it sits on.
_ICONS_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "maya_setup", "icons"
)
_VERB_ICONS = {
    "provider": "tik_hub.png",
    "new_version": "tik_new_version.png",
    "publish": "tik_publish.png",
}
_ENGINES: Dict[str, object] = {}


def project_root(path: Optional[str]) -> Optional[str]:
    return find_project_root(path) or os.environ.get("TIK_PROJECT_ROOT") or None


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


def provider_class():
    """The provider class, built on Trigger's ``VersionControl``."""
    from tik.trigger.core.references import ItemRef, Resolved
    from tik.trigger.vcs import kinds
    from tik.trigger.vcs.provider import Context, ItemInfo, VersionControl

    def reference(item: str, role: str = "", **query) -> str:
        """``tik:<item>?role=<role>&<query>`` (role first, as Trigger's ``pinned`` keeps it)."""
        found = {"role": role} if role else {}
        found.update((k, str(v)) for k, v in query.items() if v is not None)
        return ItemRef(SCHEME, item, found).text()

    class TikManagerProvider(VersionControl):
        """Works, work versions and publishes of a Tik Manager project."""

        label = "Tik Manager"
        icon = "tik_manager"
        scheme = SCHEME

        def verb_icon(self, verb: str):
            """Tik Manager's own shelf icons (the Maya setup's, TM4's official ones): the
            TIK logo for the provider, New Version and Publish for those verbs."""
            from pathlib import Path

            name = _VERB_ICONS.get(verb)
            if not name:
                return None
            path = Path(_ICONS_DIR) / name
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

            chosen = picker.pick(project_root(vcs.host.session_path), kind, extensions)
            return str(chosen["path"]) if chosen else ""

        def new_version(self, host) -> str:
            session = session_for(host.session_path, Trigger3Handler(host))
            if session is None or session.context() is None:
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

        def open(self, host) -> str:
            picked = self.browse(kinds.SESSION, [".tr"], "open")
            if picked:
                host.open(picked)
            return picked

        def launch(self, host) -> None:
            from tik_bridge.trigger3_setup import launch

            launch.ATTACH.show_hub()

        # -- what a reference names ----------------------------------------------------

        def _engine(self):
            from tik.trigger import vcs

            engine = engine_for(vcs.host.session_path)
            if engine is None:
                raise LookupError(
                    "the session is not in a Tik Manager project (save it in one, or set "
                    "TIK_PROJECT_ROOT)"
                )
            engine.refresh()
            return engine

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
            engine = self._engine()
            if ref.work_version is not None:
                _work, version = self._work_version(engine, ref)
                where = engine.locate(version.id)
            else:
                _publish, version = self._publish_version(engine, ref)
                where = engine.locate(version.id, self._role(version, ref))
            if where.path is None:
                raise LookupError(where.reason)
            extensions = tuple(e.lower() for e in kinds.EXTENSIONS.get(ref.role) or ())
            path = _data_file(where.path, ref.role, extensions)
            info = self.describe(ref)
            return Resolved(path, info.log_line() if info is not None else "")

        def describe(self, ref):
            engine = self._engine()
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
            )

        def versions(self, ref, writable: bool = False) -> list:
            engine = self._engine()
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
                                ref=reference(publish.id, role, via=via),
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
                            ref=reference(publish.id, role, v=_number(version)),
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
                            ref=reference(work.id, role, wv=_number(version)),
                        )
                    )
            return out

        def pick(self, kind: str, extensions: list, writable: bool) -> str:
            from tik.trigger import vcs

            chosen = picker.pick(
                project_root(vcs.host.session_path),
                kind,
                extensions,
                published_only=not writable,
            )
            if not chosen:
                return ""
            if chosen.get("kind") == "work_version":
                return reference(str(chosen["work_id"]), kind, wv=int(chosen["number"]))
            role = str(chosen.get("role") or "") or kind
            if chosen.get("kind") == "publish":
                return reference(str(chosen["publish_id"]), role, via=chosen.get("via"))
            return reference(str(chosen["publish_id"]), role, v=int(chosen["number"]))

        # -- making versions -----------------------------------------------------------

        def new_data_version(self, ref) -> str:
            """The next work version of the stream, a copy of what ``ref`` names: a work
            version's file as it is, or a publish version's element as it was published
            (the work version it came from may have changed since)."""
            engine = self._engine()
            if ref.work_version is not None:
                work, version = self._work_version(engine, ref)
                return reference(
                    work.id, ref.role, wv=_number(engine.continue_from(version.id, _NEW))
                )
            _publish, published = self._publish_version(engine, ref)
            where = engine.locate(published.id, self._role(published, ref))
            if where.path is None:
                raise LookupError(where.reason)
            source = engine.get(str(published.body.get("work_version_id") or ""))
            made = engine.continue_from(source.id, _NEW)
            engine.save(made.id, _CopiedFrom(where.path))
            return reference(source.parent_id, ref.role, wv=_number(made))

        def new_work(self, kind: str, name: str) -> str:
            """Save New Work: a new data stream where the artist says (the hub's Save New
            Work dialog, ``name`` suggested), a work whose v001 is a folder holding an
            empty file of the kind for Capture to write (Trigger reads an empty file as
            nothing captured yet). A name the category already has is the next work
            version of that work. ``""`` when cancelled."""
            extension = (kinds.EXTENSIONS.get(kind) or (".dat",))[0]

            def fill(folder: str) -> None:
                open(os.path.join(folder, (kind or "data") + extension), "wb").close()

            return self._new_stream(kind, name, fill, "New %s from Trigger" % (kind or "data"))

        def new_work_from_file(self, kind: str, name: str, path, beside=None) -> str:
            """Save New Work over a plain file: as :meth:`new_work`, but v001 is the file
            at ``path``, keeping its name, with ``beside`` (the folder the action keeps
            next to it: the weights payloads) as the folder named after it."""
            source = str(path)
            if not os.path.isfile(source):
                raise LookupError("there is no file at %s" % source)

            def fill(folder: str) -> None:
                target = os.path.join(folder, os.path.basename(source))
                shutil.copyfile(source, target)
                if beside is not None and os.path.isdir(str(beside)):
                    shutil.copytree(str(beside), os.path.splitext(target)[0])

            return self._new_stream(kind, name, fill, "%s from Trigger" % os.path.basename(source))

        def _new_stream(self, kind: str, name: str, fill, notes: str) -> str:
            """A work where the Save New Work dialog says, whose v001 is a folder ``fill``
            writes. The dialog offers the project's categories: none is ever made here."""
            from tik.trigger import vcs

            session = session_for(vcs.host.session_path, Trigger3Handler(vcs.host))
            ctx = session.context() if session is not None else None
            if ctx is None:
                raise LookupError("the session is not a Tik Manager work")
            chosen = picker.ask_new_work(
                session.engine.project_root, DATA_DCC, ctx.category_id, name.strip()
            )
            if not chosen:
                return ""
            engine = session.engine
            work_name = str(chosen.get("name") or "").strip()
            scratch = tempfile.mkdtemp(prefix="tik_trigger_")
            try:
                folder = os.path.join(scratch, work_name or kind or "data")
                os.makedirs(folder)
                fill(folder)
                work, version, _created = engine.create_work_from_file(
                    str(chosen["category_id"]),
                    work_name,
                    folder,
                    dcc=DATA_DCC,
                    notes=str(chosen.get("notes") or "").strip() or notes,
                )
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
            return reference(work.id, kind, wv=_number(version))

        # -- publishing data -----------------------------------------------------------

        def check(self, ref) -> str:
            """A work version whose file changed after it was frozen (published, or
            someone else's) cannot be published: its record says otherwise."""
            if ref.work_version is None:
                return ""
            engine = self._engine()
            _work, version = self._work_version(engine, ref)
            if engine.locate(version.id).path is None:
                return engine.locate(version.id).reason
            if not engine.scene_changed(version.id):
                return ""
            if engine.index.publish_versions_of_work_version(version.id):
                why = "it is published"
            elif not engine.principal.is_me(version.body.get("author")):
                why = "it is %s's" % version.body.get("author")
            else:
                return ""
            return (
                "wv%03d changed after it was saved, and %s: make a New Version of the field "
                "and capture again" % (_number(version), why)
            )

        def publish_data(self, ref, notes: str) -> str:
            """Publish the work version (its file as Capture left it: the new hash is
            recorded first); an unchanged one keeps the publish version it has."""
            engine = self._engine()
            _work, version = self._work_version(engine, ref)
            role = ref.role or SNAPSHOT_ROLE
            changed = engine.scene_changed(version.id)
            done = engine.index.publish_versions_of_work_version(version.id)
            if done and not changed:
                newest = max(done, key=_number)
                return reference(newest.parent_id, ref.role, v=_number(newest))
            if changed:
                engine.save(version.id, _Recorded())
            published = engine.publish_snapshot(
                version.id, notes or "Published from Trigger", role=role
            )
            return reference(published.parent_id, ref.role, v=_number(published))

        def input_ids(self, values) -> List[str]:
            """The publish version ids of pinned references (a publish's inputs)."""
            from tik.trigger.core import references

            engine = self._engine()
            found: List[str] = []
            for value in values:
                if not references.is_reference(value):
                    continue
                ref = references.parse(value)
                if ref.scheme != SCHEME or ref.work_version is not None:
                    continue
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
