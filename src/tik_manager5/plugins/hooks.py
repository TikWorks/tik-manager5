"""Save and publish hooks (TM5-170): who runs them, in what order, and what is recorded.

TM4's DCC handlers had ``pre_publish``, ``post_publish`` and ``post_save`` methods with no
arguments: a hook could not see what was made, could not stop a publish, and a studio could
add one only by editing handler code. TM5 hooks are plugins (:class:`~tik_manager5.plugins.Hook`)
loaded like validators: from entry points and the studio, project and user plugin folders
(``tik_manager5.plugins.folders``), so the studio's plugin approval applies to them too.

- A hook subscribes to record kinds (``work_version``, ``publish_version``) and gets the
  write-once record in ``post``.
- ``pre`` runs before a number is claimed. The first :class:`~tik_manager5.plugins.Veto`
  stops the save or the publish; a pre hook that crashes stops it too (a pipeline check
  that cannot run never reads as passed).
- ``post`` never fails what was written: a crash is logged and comes back as a failed
  :class:`HookOutcome` the caller shows.

In-process listeners (:meth:`Hooks.listen`) hear every ``post`` event without being
plugins: a DCC panel refreshes its version list there.

Python 3.9 syntax: the bridge imports this inside DCCs.
"""

from __future__ import annotations

import logging
import os
import traceback
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from tik_manager5.plugins.api import Hook, HookEvent, Veto
from tik_manager5.plugins.registry import PluginInfo, PluginLoadError, PluginRegistry

__all__ = ["HookOutcome", "Hooks", "load_hooks", "hook_pins", "run_pre"]

_log = logging.getLogger(__name__)

Listener = Callable[[HookEvent], Any]


@dataclass(frozen=True)
class HookOutcome:
    """What one hook did. ``state`` is ``ok``, ``vetoed`` or ``failed``."""

    hook: str
    label: str
    version: str
    sha256: str | None
    scope: str
    phase: str
    state: str
    message: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "hook": self.hook,
            "label": self.label,
            "version": self.version,
            "sha256": self.sha256,
            "scope": self.scope,
            "phase": self.phase,
            "state": self.state,
            "message": self.message,
        }

    @property
    def line(self) -> str:
        """What the artist reads, or "" when there is nothing to say."""
        if self.state == "failed":
            return f"{self.label} failed after the {_noun(self.phase)}: {self.message}"
        return self.message


def _noun(phase: str) -> str:
    return "save" if phase == "post_save" else "publish" if phase == "post_publish" else "save"


def hook_pins(infos: Iterable[PluginInfo], phase: str) -> list[dict[str, Any]]:
    """The hooks that run, pinned by version and source hash, for a record's provenance."""
    return [
        {
            "hook": i.name,
            "version": i.version,
            "sha256": i.sha256,
            "scope": i.scope,
            "origin": i.origin,
            "phase": phase,
        }
        for i in infos
    ]


class Hooks:
    """The hooks an engine (or a DCC session) runs.

    ``infos`` are the loaded hook plugins; ``loader`` is called once, the first time they
    are needed, when ``infos`` is None (the engine loads the plugin folders lazily, so an
    engine that never saves loads no plugin code).
    """

    def __init__(
        self,
        infos: Iterable[PluginInfo] | None = None,
        loader: Callable[[], PluginRegistry] | None = None,
    ) -> None:
        self._infos: list[PluginInfo] | None = None if infos is None else list(infos)
        self._loader = loader
        self._listeners: list[Listener] = []
        #: Plugins that did not load while looking for hooks.
        self.errors: list[PluginLoadError] = []

    @classmethod
    def from_registry(cls, registry: PluginRegistry) -> Hooks:
        hooks = cls()
        hooks.use(registry)
        return hooks

    def use(self, registry: PluginRegistry) -> None:
        """Run the hooks ``registry`` loaded (the DCC session's, with its DCC's folders)."""
        self._infos = registry.plugins("hook")
        self.errors = list(registry.errors)

    def infos(self) -> list[PluginInfo]:
        if self._infos is None:
            self._infos = []
            if self._loader is not None:
                try:
                    registry = self._loader()
                except Exception as exc:  # noqa: BLE001 - no hook beats a broken save
                    _log.warning("could not load save and publish hooks: %s", exc)
                    self.errors.append(PluginLoadError("hook", "plugin folders", str(exc)))
                else:
                    self._infos = registry.plugins("hook")
                    self.errors = list(registry.errors)
        return list(self._infos)

    # -- listeners ---------------------------------------------------------------------

    def listen(self, listener: Listener) -> Listener:
        """Hear every ``post`` event in this process (a panel refreshing its versions)."""
        self._listeners.append(listener)
        return listener

    def unlisten(self, listener: Listener) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    # -- running -------------------------------------------------------------------------

    def subscribed(
        self, record_kind: str, action: str, phase: str, dcc: str | None = None
    ) -> list[PluginInfo]:
        """The hooks a ``phase`` (``pre`` or ``post``) of ``action`` on ``record_kind`` runs,
        in load order. A hook for another DCC is left out; with no DCC known, every one runs."""
        method = "pre" if phase == "pre" else "post"
        out = []
        for info in self.infos():
            plugin = info.plugin
            if not plugin.subscribes(record_kind, action):
                continue
            if dcc and not info.runs_in(dcc):
                continue
            if getattr(plugin, method) is getattr(Hook, method):
                continue
            out.append(info)
        return out

    def pins(
        self, record_kind: str, action: str, phase: str, dcc: str | None = None
    ) -> list[dict[str, Any]]:
        return hook_pins(self.subscribed(record_kind, action, phase, dcc), phase)

    def pre(self, event: HookEvent) -> list[HookOutcome]:
        """Run every subscribed pre hook. Raises :class:`Veto` at the first that says no
        (or crashes); returns what each one did otherwise."""
        outcomes = []
        for info in self.subscribed(event.record_kind, event.action, "pre", event.dcc or None):
            outcomes.append(run_pre(info, event))
        return outcomes

    def post(self, event: HookEvent) -> list[HookOutcome]:
        """Run every subscribed post hook, then the listeners. Never raises."""
        phase = "post_publish" if event.record_kind == "publish_version" else "post_save"
        outcomes = []
        for info in self.subscribed(event.record_kind, event.action, "post", event.dcc or None):
            try:
                line = info.plugin().post(event)
            except Exception as exc:  # noqa: BLE001 - the record is written; say so, go on
                _log.warning("hook %s failed after %s: %s", info.name, event.action, exc)
                outcomes.append(_outcome(info, phase, "failed", str(exc), traceback.format_exc()))
            else:
                outcomes.append(_outcome(info, phase, "ok", str(line) if line else ""))
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception:  # noqa: BLE001 - a panel's trouble never fails a save
                _log.warning("hook listener %r failed", listener, exc_info=True)
        return outcomes


def run_pre(info: PluginInfo, event: HookEvent) -> HookOutcome:
    """Run one hook's ``pre``. Raises :class:`Veto` (with the hook named) when it says no
    or cannot run."""
    label = info.label or info.name
    try:
        info.plugin().pre(event)
    except Veto as veto:
        raise veto.bound(info.name, label, event.action) from None
    except Exception as exc:
        _log.warning("hook %s could not run before %s: %s", info.name, event.action, exc)
        why = f"it could not run ({type(exc).__name__}: {exc})"
        raise Veto(why, info.name, label, event.action) from exc
    return _outcome(info, "pre", "ok")


def _outcome(info: PluginInfo, phase: str, state: str, message: str = "", detail: str = ""):
    return HookOutcome(
        hook=info.name,
        label=info.label or info.name,
        version=info.version,
        sha256=info.sha256,
        scope=info.scope,
        phase=phase,
        state=state,
        message=message,
        detail=detail,
    )


def load_hooks(
    project_root: str | os.PathLike[str] | None,
    dcc: str | None = None,
    folders: Sequence[Any] | None = None,
    entry_points: bool = True,
) -> PluginRegistry:
    """A registry with what the plugin folders and entry points hold, for their hooks:
    each folder's own files, and with ``dcc`` its ``<dcc>`` folder's (as a publish loads them)."""
    from tik_manager5.plugins.folders import load_plugins

    registry = PluginRegistry()
    load_plugins(registry, dcc, project_root, folders=folders, entry_points=entry_points)
    return registry
