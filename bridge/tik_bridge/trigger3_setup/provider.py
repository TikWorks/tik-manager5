"""Tik Manager as a Trigger version control provider (TM4's ``plugins/tik_manager``).

Trigger asks its provider where the session sits (``context``: shown in its version
control panel, with whether it is the latest version), for a path (``browse``: the Tik
Manager button on every file field), for a new version, to open a session, to file a file
it made, and to show the hub.

Better than TM4: every call works through a TM5 :class:`Session` over its own
:class:`Trigger3Handler`, so nothing is re-initialised globally (TM4 re-initialised
tik_manager4 for Trigger before every call, inside a Maya that also runs Tik Manager's
Maya integration); the picker is the hub's generic one (``tik-hub --pick``,
``tik_bridge.picker``), which never opens anything into the session; and ``is_latest`` is
the session context's own (``SessionContext.is_latest``), the same for every DCC.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

import os
from typing import Dict, Optional

from tik_bridge import picker
from tik_bridge.handlers.trigger3 import Trigger3Handler
from tik_bridge.session import EngineUnavailable, Session, find_project_root, open_engine

__all__ = ["PROVIDER_NAME", "context_for", "provider_class", "register"]

PROVIDER_NAME = "tik_manager"
_ENGINES: Dict[str, object] = {}


def project_root(path: Optional[str]) -> Optional[str]:
    return find_project_root(path) or os.environ.get("TIK_PROJECT_ROOT") or None


def session_for(path: Optional[str], handler: Trigger3Handler) -> Optional[Session]:
    """A Session on the project ``path`` is in (one engine per project, kept)."""
    root = project_root(path)
    if not root:
        return None
    engine = _ENGINES.get(root)
    if engine is None:
        engine = _ENGINES[root] = open_engine(root)
    return Session(engine, handler)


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


def provider_class():
    """The provider class, built on Trigger's ``VersionControl``."""
    from tik.trigger.vcs import kinds
    from tik.trigger.vcs.provider import Context, VersionControl

    class TikManagerProvider(VersionControl):
        """Works, work versions and publishes of a Tik Manager project."""

        label = "Tik Manager"
        icon = "tik_manager"

        def available(self) -> bool:
            try:
                import tik_manager5  # noqa: F401
            except ImportError:
                return False
            return True

        def context(self, session_path: str):
            found = context_for(session_path)
            if found is None:
                return None
            label, number, is_latest, detail = found
            return Context(label=label, version=number, is_latest=is_latest, detail=detail)

        def browse(self, kind: str, extensions: list, mode: str) -> str:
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

        def publish_file(self, kind: str, path, host) -> None:
            """File a file Trigger made (guides, weights...) as a work of its own in the
            session's category, verified by sha256 (New Work from File)."""
            session = session_for(host.session_path, Trigger3Handler(host))
            ctx = session.context() if session is not None else None
            if ctx is None:
                _pop_error(host, "The session is not a Tik Manager work.")
                return
            name = os.path.splitext(os.path.basename(str(path)))[0]
            session.engine.create_work_from_file(
                ctx.category_id, name, str(path), notes="From Trigger (%s)" % kind
            )

        def launch(self, host) -> None:
            from tik_bridge.trigger3_setup import launch

            launch.ATTACH.show_hub()

    return TikManagerProvider


def register():
    """Register the provider with Trigger (the installed plugin file calls this)."""
    from tik.trigger.vcs import register_provider

    return register_provider(PROVIDER_NAME)(provider_class())
