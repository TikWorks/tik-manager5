"""Plugin API v1: the base classes every validator, extractor, ingestor and extension subclasses.

The surface here is deliberately small and versioned. A plugin declares the
API version it was written against in ``api_version``; the registry refuses a
plugin that needs a newer API than this engine provides.

This module is imported inside DCCs by the bridge, so it keeps Python 3.9
syntax at runtime even though the engine targets 3.11: no ``match``, no
``X | Y`` outside annotations, no 3.10+ only stdlib names.
"""

from __future__ import annotations

import inspect
import traceback
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from tik_manager5.core.errors import TikError
from tik_manager5.plugins.settings import Setting, defaults_from_schema

if TYPE_CHECKING:
    from tik_manager5.plugins.dcc import DccHandler, Transport

__all__ = [
    "PLUGIN_API_VERSION",
    "KINDS",
    "PluginFailure",
    "PluginSkipped",
    "ValidationState",
    "ValidationResult",
    "ExtractedElement",
    "IngestRequest",
    "InputStamp",
    "PluginContext",
    "Plugin",
    "Validator",
    "Extractor",
    "Ingestor",
    "Extension",
    "ExtensionContext",
]

#: The plugin API this engine provides. Bump only for incompatible changes.
PLUGIN_API_VERSION = 1

#: Every plugin kind the registry knows.
KINDS = ("validator", "extractor", "ingestor", "extension")


class PluginFailure(TikError):
    """A plugin could not do its job. ``message`` is for artists, ``detail`` for TDs."""

    def __init__(self, message: str, detail: str = ""):
        super().__init__(message)
        self.message = message
        self.detail = detail


class PluginSkipped(PluginFailure):
    """The plugin cannot run here (missing DCC feature or licence) and wrote nothing."""


class ValidationState(str, Enum):  # noqa: UP042 - StrEnum is 3.11+, the bridge runs 3.9
    OK = "ok"
    WARNING = "warning"
    FAILED = "failed"


@dataclass(frozen=True)
class ValidationResult:
    """What a validator found.

    ``message`` is shown to the artist. ``plugin`` and ``detail`` (a traceback,
    when the validator crashed) are diagnostic metadata. ``fix`` and ``select``
    are bound by :meth:`Validator.run` when the validator supports them.
    """

    state: ValidationState
    message: str = ""
    items: tuple[str, ...] = ()
    plugin: str = ""
    detail: str = ""
    ignorable: bool = True
    fix: Callable[[], ValidationResult] | None = field(default=None, compare=False, repr=False)
    select: Callable[[], None] | None = field(default=None, compare=False, repr=False)

    @classmethod
    def ok(cls, message: str = "", **kwargs: Any) -> ValidationResult:
        return cls(ValidationState.OK, message, **kwargs)

    @classmethod
    def warning(cls, message: str, items: Sequence[str] = (), **kwargs: Any) -> ValidationResult:
        return cls(ValidationState.WARNING, message, tuple(items), **kwargs)

    @classmethod
    def failed(cls, message: str, items: Sequence[str] = (), **kwargs: Any) -> ValidationResult:
        return cls(ValidationState.FAILED, message, tuple(items), **kwargs)

    @property
    def passed(self) -> bool:
        """True unless the state is ``failed``. Warnings pass."""
        return self.state is not ValidationState.FAILED

    @property
    def can_fix(self) -> bool:
        return self.fix is not None

    @property
    def can_select(self) -> bool:
        return self.select is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "plugin": self.plugin,
            "state": self.state.value,
            "message": self.message,
            "items": list(self.items),
        }


@dataclass(frozen=True)
class ExtractedElement:
    """One file or directory an extractor wrote, and the role it plays in the publish version.

    ``path`` is absolute; the engine makes it project-relative when it commits.
    ``meta`` carries optional extractor facts (for example a bundle's contents).
    """

    role: str
    path: Path
    meta: Mapping[str, Any] = field(default_factory=dict, compare=False)

    def __iter__(self):
        # Unpacks as ``role, path`` so the engine can treat it as a pair.
        yield self.role
        yield self.path


@dataclass(frozen=True)
class IngestRequest:
    """Bring one publish version element into the open scene.

    For a frame sequence ``sequential`` is true, ``path`` is its first frame (or the
    piece's pattern) and ``frames`` says what the publish recorded:
    ``{pattern, first_file, first, last, padding, count, missing, missing_count}``
    (``missing`` as ``[[first, last], ...]``). ``colorspace`` is the element's, when the
    extractor recorded one."""

    publish_version_id: str
    number: int
    role: str
    path: Path
    mode: str = "import"  # "import" or "reference"
    namespace: str = ""
    sequential: bool = False
    frames: Mapping[str, Any] | None = None
    colorspace: str = ""


@dataclass(frozen=True)
class InputStamp:
    """What an ingestor brought in, for the engine's dependency tracking."""

    publish_version_id: str
    number: int

    def to_dict(self) -> dict[str, Any]:
        return {"publish_version_id": self.publish_version_id, "number": self.number}


@dataclass(frozen=True)
class PluginContext:
    """Everything a plugin may read about the current run. Plugins never write to it.

    ``category`` is the work's category (``Model``, ``Rig``...), ``name`` the base name
    for output files (the work name), ``publish_version`` the publish version number
    being written, ``metadata`` the resolved project/task metadata (fps, resolution,
    ...), ``settings`` this plugin's merged settings.
    """

    dcc: DccHandler | None = None
    category: str = ""
    name: str = ""
    publish_version: int | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    settings: Mapping[str, Any] = field(default_factory=dict)
    output_dir: Path | None = None
    elements: tuple[ExtractedElement, ...] = ()
    transport: Transport | None = None
    #: On an ingest: the resolved metadata of the work that published the element.
    #: ``category`` is then that work's category and ``metadata`` the receiving task's.
    source_metadata: Mapping[str, Any] = field(default_factory=dict)
    #: The project's preview settings (``preview`` section of ``tik_manager5.core.settings``:
    #: resolution, HUDs, viewport, conversion), for extractors that make previews.
    preview: Mapping[str, Any] = field(default_factory=dict)
    #: Which record set each ``metadata`` key (``{"start_frame": "SH010"}``), so the
    #: Publish window and the publish's provenance can say where a value came from.
    metadata_from: Mapping[str, str] = field(default_factory=dict)

    def with_settings(self, settings: Mapping[str, Any]) -> PluginContext:
        return replace(self, settings=dict(settings))


class Plugin:
    """Common declarations. Subclass :class:`Validator`, :class:`Extractor` or :class:`Ingestor`.

    ``name`` is the stable id (defaults to the lowercased class name), ``label``
    the human name, ``dcc`` the DCC it runs in (``"*"`` for any), ``version``
    the plugin's own version string, ``settings`` its declared settings and
    their defaults (a plain value or a :class:`Setting`; a plain dict is a group).

    For publish workflows (``tik_manager5.workflows``, decision 0006): ``requires`` names the
    element roles a step needs from earlier steps, ``produces`` the roles it writes
    (an extractor produces its ``role`` when this is empty). ``uses_publish_version``
    says whether the plugin's output depends on the publish version number (TM4
    extractors put ``v003`` in file names); when false, a re-run may reuse its output
    under a new number.
    """

    kind: ClassVar[str] = ""
    name: ClassVar[str] = ""
    label: ClassVar[str] = ""
    dcc: ClassVar[str] = "*"
    version: ClassVar[str] = "1"
    api_version: ClassVar[int] = PLUGIN_API_VERSION
    settings: ClassVar[Mapping[str, Setting | Any]] = {}
    requires: ClassVar[tuple[str, ...]] = ()
    produces: ClassVar[tuple[str, ...]] = ()
    uses_publish_version: ClassVar[bool] = True

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if not cls.__dict__.get("name"):
            cls.name = cls.__name__.lower()
        if not cls.__dict__.get("label"):
            cls.label = cls.__name__

    @classmethod
    def is_abstract(cls) -> bool:
        """True for the bases themselves and anything marked ``abstract = True``."""
        return cls in _BASES or bool(cls.__dict__.get("abstract", False))

    @classmethod
    def source_path(cls) -> Path | None:
        """The file this plugin's code lives in, for provenance hashing."""
        try:
            source = inspect.getsourcefile(cls)
        except (TypeError, OSError):
            return None
        return Path(source) if source else None

    def default_settings(self) -> dict[str, Any]:
        """Setting values before any studio override. Override to compute them live."""
        return defaults_from_schema(self.settings_schema())

    def settings_schema(self) -> Mapping[str, Setting | Any]:
        return self.settings


class Validator(Plugin):
    """Checks the scene (``target = "scene"``) or an extracted package (``"package"``).

    Implement :meth:`check`. Implement :meth:`fix` and/or :meth:`select` to
    offer those actions; the runner detects them by override.
    """

    kind: ClassVar[str] = "validator"
    target: ClassVar[str] = "scene"
    ignorable: ClassVar[bool] = True
    enabled_by_default: ClassVar[bool] = True

    def check(self, context: PluginContext) -> ValidationResult:
        raise NotImplementedError

    def fix(self, context: PluginContext, result: ValidationResult) -> ValidationResult:
        """Repair what :meth:`check` found and return the new result."""
        raise NotImplementedError

    def select(self, context: PluginContext, result: ValidationResult) -> None:
        """Select the offending items in the DCC."""
        raise NotImplementedError

    @property
    def fixable(self) -> bool:
        return _overrides(self, "fix", Validator)

    @property
    def selectable(self) -> bool:
        return _overrides(self, "select", Validator)

    def run(self, context: PluginContext) -> ValidationResult:
        """Run :meth:`check`, turn a crash into a failed result, and bind the actions."""
        try:
            result = self.check(context)
            if not isinstance(result, ValidationResult):
                raise TypeError(
                    f"check() must return a ValidationResult, got {type(result).__name__}"
                )
        except Exception as exc:
            return ValidationResult.failed(
                f"{self.label} could not run: {exc}",
                plugin=self.name,
                detail=traceback.format_exc(),
                ignorable=False,
            )
        return self._bind(context, result)

    def _bind(self, context: PluginContext, result: ValidationResult) -> ValidationResult:
        fix = None
        select = None
        if result.state is not ValidationState.OK:
            if self.fixable:

                def fix() -> ValidationResult:
                    try:
                        fixed = self.fix(context, result)
                    except Exception as exc:
                        return replace(
                            result,
                            message=f"{self.label} could not fix: {exc}",
                            detail=traceback.format_exc(),
                        )
                    return self._bind(context, fixed)

            if self.selectable:

                def select() -> None:
                    self.select(context, result)

        return replace(
            result,
            plugin=result.plugin or self.name,
            ignorable=result.ignorable and self.ignorable,
            fix=fix,
            select=select,
        )


class Extractor(Plugin):
    """Writes one or more files into ``output_dir`` and says what they are.

    ``role`` names the element (``"source"``, ``"alembic"``, ``"usd"``...),
    ``extensions`` the file types it writes. Return one :class:`ExtractedElement`
    per written file or directory; every path must be inside ``output_dir``.
    """

    kind: ClassVar[str] = "extractor"
    role: ClassVar[str] = ""
    extensions: ClassVar[tuple[str, ...]] = ()
    optional: ClassVar[bool] = False

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if not cls.__dict__.get("role") and not cls.role:
            cls.role = cls.name

    def extract(self, output_dir: Path, context: PluginContext) -> list[ExtractedElement]:
        raise NotImplementedError

    def element(self, path: Path | str, role: str | None = None, **meta: Any) -> ExtractedElement:
        """Convenience: an element with this extractor's role."""
        return ExtractedElement(role or self.role, Path(path), dict(meta))


class Ingestor(Plugin):
    """Brings a publish version element into the scene.

    ``roles`` and ``extensions`` limit what it accepts (empty means any).
    ``modes`` lists what it can do: ``"import"`` and/or ``"reference"``.
    :meth:`ingest` must return the :class:`InputStamp` of the publish version it brought in.
    """

    kind: ClassVar[str] = "ingestor"
    roles: ClassVar[tuple[str, ...]] = ()
    extensions: ClassVar[tuple[str, ...]] = ()
    modes: ClassVar[tuple[str, ...]] = ("import",)

    def accepts(self, role: str, path: Path | str, mode: str = "import") -> bool:
        if mode not in self.modes:
            return False
        if self.roles and role not in self.roles:
            return False
        if self.extensions:
            path = Path(path)
            if not path.is_dir() and path.suffix.lower() not in {
                e.lower() for e in self.extensions
            }:
                return False
        return True

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        raise NotImplementedError

    def stamp(self, request: IngestRequest) -> InputStamp:
        return InputStamp(request.publish_version_id, request.number)


@dataclass(frozen=True)
class ExtensionContext:
    """What an extension reads when it runs (TM5-154).

    ``session`` is the bridge's ``Session`` for the open project: its
    ``apply_project_settings``, ``inventory``, ``update_input`` and ``reload_input`` are the
    same calls the hub's own buttons make. ``scene`` is the open work version
    (``Session.context()`` as a dict: work, category, number, path...), None when the scene
    is not a work version. ``metadata`` is that work's resolved metadata and ``settings``
    this extension's settings (its defaults, then the studio's and the project's).
    """

    dcc: DccHandler | None = None
    session: Any = None
    scene: Mapping[str, Any] | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    settings: Mapping[str, Any] = field(default_factory=dict)
    project_root: Path | None = None


class Extension(Plugin):
    """A DCC tool in the hub's Tools menu (TM4's extensions: Set FPS, Set Ranges, Reload
    All References). It runs inside the DCC through ``dcc.run_extension``, never with Qt:
    the hub draws the menu and shows what :meth:`run` returns.

    ``menu`` is the submenu it sits in (``"Scene"``, ``"Rigging/Tools"``; "" for the top),
    ``order`` its place there (lower first). ``needs_work`` hides nothing but disables it
    until the scene is a work version; ``needs_capabilities`` names the DCC handler
    capabilities it uses (``fps``, ``ranges``, ``reload``...), and a DCC without them does
    not list it. ``confirm`` is a question the hub asks before running it. Override
    :meth:`preview` to say what it would change: the hub shows that and asks first.
    Studios add their own in ``<studio folder>/plugins/<dcc>/extension`` (or any plugin
    folder), the project in ``.tik/plugins``, a person in their own plugin folder.
    """

    kind: ClassVar[str] = "extension"
    menu: ClassVar[str] = ""
    order: ClassVar[int] = 100
    needs_work: ClassVar[bool] = False
    needs_capabilities: ClassVar[tuple[str, ...]] = ()
    confirm: ClassVar[str] = ""

    def available(self, context: ExtensionContext) -> str:
        """ "" when it can run now, else why not (shown on the disabled menu item)."""
        if self.needs_work and not context.scene:
            return "Open or save a work version first."
        return ""

    def preview(self, context: ExtensionContext) -> list[str] | None:
        """What :meth:`run` would change, one line each; None when it does not say."""
        return None

    def run(self, context: ExtensionContext) -> str | None:
        """Do the work and return a sentence for the artist. Raise :class:`PluginFailure`
        to report a failure in the artist's words."""
        raise NotImplementedError

    @property
    def previews(self) -> bool:
        return _overrides(self, "preview", Extension)


_BASES = (Plugin, Validator, Extractor, Ingestor, Extension)


def _overrides(obj: object, method: str, base: type) -> bool:
    return getattr(type(obj), method, None) is not getattr(base, method)
