"""Drive validators then extractors, and ingestors, for the engine.

The runner knows nothing about records, claims or commits. The engine hands
it an output directory; it hands back the ``(role, path)`` pairs written there
plus the validation report, and the engine decides whether to commit.

Order of a publish run, mirroring TM4's ``Publisher``:

1. scene validators, in the order given (stop at the first failure if asked);
2. unless a blocking failure remains: extractors, in the order given, into
   ``output_dir``;
3. package validators over the extracted elements.
"""

from __future__ import annotations

import traceback
import warnings
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from tik_manager5.plugins.api import (
    ExtractedElement,
    Extractor,
    Ingestor,
    IngestRequest,
    InputStamp,
    Plugin,
    PluginContext,
    PluginFailure,
    PluginSkipped,
    ValidationResult,
    ValidationState,
    Validator,
)
from tik_manager5.plugins.dcc import DccHandler, FilesystemTransport, Transport
from tik_manager5.plugins.registry import PluginRegistry
from tik_manager5.plugins.settings import (
    METADATA,
    SettingsWarning,
    merge_settings,
    resolve_settings,
)

__all__ = [
    "ValidationReport",
    "ExtractionOutcome",
    "PublishRunResult",
    "PublishRunner",
    "extract_with",
    "run_ingest",
]


@dataclass
class ValidationReport:
    results: list[ValidationResult] = field(default_factory=list)
    ignored: frozenset[str] = frozenset()
    stopped_early: bool = False
    #: The positions in ``results`` the artist ignored, when a plugin has several results and
    #: not all are ignored (a workflow's steps); None: by the plugin's name in ``ignored``.
    ignored_at: frozenset[int] | None = None

    def _is_ignored(self, index: int, result: ValidationResult) -> bool:
        if self.ignored_at is None:
            return result.ignorable and result.plugin in self.ignored
        return result.ignorable and index in self.ignored_at

    @property
    def blocking(self) -> list[ValidationResult]:
        """Failures that stop the publish: failed and not ignored by the artist."""
        return [
            r
            for i, r in enumerate(self.results)
            if r.state is ValidationState.FAILED and not self._is_ignored(i, r)
        ]

    @property
    def passed(self) -> bool:
        return not self.blocking

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "results": [
                dict(r.to_dict(), ignored=self._is_ignored(i, r))
                for i, r in enumerate(self.results)
            ],
        }


@dataclass
class ExtractionOutcome:
    plugin: str
    state: str  # "ok", "failed" or "skipped"
    elements: list[ExtractedElement] = field(default_factory=list)
    message: str = ""
    detail: str = ""


@dataclass
class PublishRunResult:
    report: ValidationReport
    extractions: list[ExtractionOutcome] = field(default_factory=list)
    package_report: ValidationReport = field(default_factory=ValidationReport)
    warnings: list[str] = field(default_factory=list)

    @property
    def elements(self) -> list[tuple[str, Path]]:
        """``[(role, path)]`` for the engine to commit."""
        return [(e.role, e.path) for x in self.extractions for e in x.elements]

    @property
    def ok(self) -> bool:
        """Validation passed, something was written, no extractor failed, package validated."""
        return (
            self.report.passed
            and self.package_report.passed
            and bool(self.elements)
            and all(x.state != "failed" for x in self.extractions)
        )


class PublishRunner:
    """Run the publish plugins of one DCC.

    ``studio_settings`` is the project's override, ``{plugin_name: {key: value}}``.
    ``plugin_settings`` are the scoped layers under it, nearest last:
    ``[("studio", {plugin: {...}}), ("project", {plugin: {...}})]`` (TM5-169). The
    record's metadata goes on top of them, through each setting's ``from_metadata``.
    """

    def __init__(
        self,
        registry: PluginRegistry,
        dcc: str,
        *,
        dcc_handler: DccHandler | None = None,
        transport: Transport | None = None,
        studio_settings: Mapping[str, Mapping[str, Any]] | None = None,
        plugin_settings: Sequence[tuple[str, Mapping[str, Mapping[str, Any]]]] = (),
    ) -> None:
        self.registry = registry
        self.dcc = dcc
        self.dcc_handler = dcc_handler
        self.transport = transport or FilesystemTransport()
        self.studio_settings = dict(studio_settings or {})
        self.plugin_settings = [(str(s), dict(v or {})) for s, v in plugin_settings]

    def settings_layers(self, plugin_name: str) -> list[tuple[str, Mapping[str, Any] | None]]:
        """The scoped settings of one plugin, farthest first, then the metadata layer."""
        layers: list[tuple[str, Mapping[str, Any] | None]] = [
            (source, values.get(plugin_name)) for source, values in self.plugin_settings
        ]
        if self.studio_settings:
            layers.append(("project", self.studio_settings.get(plugin_name)))
        return layers

    # -- public --------------------------------------------------------------

    def context(self, **kwargs: Any) -> PluginContext:
        kwargs.setdefault("dcc", self.dcc_handler)
        kwargs.setdefault("transport", self.transport)
        return PluginContext(**kwargs)

    def validate(
        self,
        context: PluginContext | None = None,
        *,
        validators: Sequence[str] | None = None,
        target: str = "scene",
        stop_on_failed: bool = False,
        ignore: Iterable[str] = (),
        warnings_out: list[str] | None = None,
    ) -> ValidationReport:
        context = context or self.context()
        report = ValidationReport(ignored=frozenset(ignore))
        for name, plugin in self._instances("validator", validators, target=target):
            if plugin is None:
                result = ValidationResult.failed(
                    f"Validation {name!r} is not installed for {self.dcc}.",
                    plugin=name,
                    ignorable=False,
                )
            else:
                assert isinstance(plugin, Validator)
                result = plugin.run(self._configure(plugin, context, warnings_out))
            report.results.append(result)
            if stop_on_failed and result.state is ValidationState.FAILED:
                report.stopped_early = True
                break
        return report

    def extract(
        self,
        output_dir: Path | str,
        context: PluginContext | None = None,
        *,
        extractors: Sequence[str] | None = None,
        warnings_out: list[str] | None = None,
    ) -> list[ExtractionOutcome]:
        output_dir = Path(output_dir)
        context = replace(context or self.context(), output_dir=output_dir)
        self.transport.before_write(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        outcomes: list[ExtractionOutcome] = []
        for name, plugin in self._instances("extractor", extractors):
            if plugin is None:
                outcomes.append(
                    ExtractionOutcome(
                        name,
                        "failed",
                        message=f"Extractor {name!r} is not installed for {self.dcc}.",
                    )
                )
                continue
            assert isinstance(plugin, Extractor)
            outcomes.append(
                self._extract_one(
                    plugin, output_dir, self._configure(plugin, context, warnings_out)
                )
            )
        written = [e.path for x in outcomes for e in x.elements]
        if written:
            self.transport.after_write(written)
        return outcomes

    def run(
        self,
        output_dir: Path | str,
        context: PluginContext | None = None,
        *,
        validators: Sequence[str] | None = None,
        extractors: Sequence[str] | None = None,
        stop_on_failed: bool = False,
        ignore: Iterable[str] = (),
    ) -> PublishRunResult:
        """Validate, extract into ``output_dir``, validate the package."""
        context = context or self.context()
        notes: list[str] = []
        ignore = frozenset(ignore)
        report = self.validate(
            context,
            validators=validators,
            stop_on_failed=stop_on_failed,
            ignore=ignore,
            warnings_out=notes,
        )
        result = PublishRunResult(report=report, warnings=notes)
        if not report.passed:
            return result
        result.extractions = self.extract(
            output_dir, context, extractors=extractors, warnings_out=notes
        )
        elements = tuple(e for x in result.extractions for e in x.elements)
        result.package_report = self.validate(
            replace(context, output_dir=Path(output_dir), elements=elements),
            validators=validators,
            target="package",
            stop_on_failed=stop_on_failed,
            ignore=ignore,
            warnings_out=notes,
        )
        return result

    # -- internals -----------------------------------------------------------

    def _instances(
        self, kind: str, names: Sequence[str] | None, *, target: str | None = None
    ) -> list[tuple[str, Plugin | None]]:
        """``(name, instance)`` in run order; the instance is None if not installed."""
        if names is None:
            infos = self.registry.plugins(kind, self.dcc)
            if kind == "validator":
                infos = [i for i in infos if i.plugin.enabled_by_default]
            pairs: list[tuple[str, type | None]] = [(i.name, i.plugin) for i in infos]
        else:
            pairs = []
            for name in names:
                try:
                    pairs.append((name, self.registry.get(kind, name, self.dcc).plugin))
                except KeyError:
                    pairs.append((name, None))
        out: list[tuple[str, Plugin | None]] = []
        for name, cls in pairs:
            if cls is None:
                # Report a missing plugin once, with the scene checks.
                if target in (None, "scene"):
                    out.append((name, None))
                continue
            if target is not None and getattr(cls, "target", "scene") != target:
                continue
            out.append((name, cls()))
        return out

    def _configure(
        self, plugin: Plugin, context: PluginContext, notes: list[str] | None
    ) -> PluginContext:
        merged = resolve_settings(
            plugin.default_settings(),
            plugin.settings_schema(),
            [*self.settings_layers(plugin.name), (METADATA, None)],
            metadata=context.metadata,
            metadata_from=context.metadata_from,
        )
        for problem in merged.warnings:
            warnings.warn(f"plugin {plugin.name!r}: {problem}", SettingsWarning, stacklevel=4)
            if notes is not None:
                notes.append(f"{plugin.name}: {problem}")
        return context.with_settings(merged.values)

    def _extract_one(
        self, plugin: Extractor, output_dir: Path, context: PluginContext
    ) -> ExtractionOutcome:
        return extract_with(plugin, output_dir, context)


def extract_with(plugin: Extractor, output_dir: Path, context: PluginContext) -> ExtractionOutcome:
    """Run one extractor into ``output_dir`` and check what it says it wrote.

    A crash, a :class:`PluginFailure` or a path that does not exist or lies outside
    ``output_dir`` is a failed outcome; :class:`PluginSkipped` or writing nothing is
    a skipped one. Never raises for the plugin's sake.
    """
    try:
        elements = list(plugin.extract(output_dir, context) or [])
    except PluginSkipped as exc:
        return ExtractionOutcome(plugin.name, "skipped", message=exc.message, detail=exc.detail)
    except PluginFailure as exc:
        return ExtractionOutcome(plugin.name, "failed", message=exc.message, detail=exc.detail)
    except Exception as exc:
        return ExtractionOutcome(
            plugin.name,
            "failed",
            message=f"{plugin.label} extraction failed: {exc}",
            detail=traceback.format_exc(),
        )
    if not elements:
        return ExtractionOutcome(plugin.name, "skipped", message=f"{plugin.label} wrote nothing")
    root = Path(output_dir).resolve()
    for element in elements:
        path = Path(element.path).resolve()
        if not path.exists():
            return ExtractionOutcome(
                plugin.name, "failed", message=f"{plugin.label} did not write {element.path}"
            )
        if path != root and root not in path.parents:
            return ExtractionOutcome(
                plugin.name,
                "failed",
                message=f"{plugin.label} wrote {element.path} outside the publish version folder",
            )
    return ExtractionOutcome(plugin.name, "ok", elements)


def run_ingest(
    ingestor: Ingestor,
    request: IngestRequest,
    context: PluginContext | None = None,
    *,
    transport: Transport | None = None,
    settings: Mapping[str, Any] | None = None,
) -> InputStamp:
    """Bring ``request`` in with ``ingestor`` and return the checked input stamp.

    ``settings`` is the studio override for this ingestor. The path goes
    through ``transport.ensure_local`` first. Raises
    :class:`PluginFailure` if the ingestor does not accept the element, fails,
    or stamps a different publish version than it was asked to bring in.
    """
    context = context or PluginContext()
    transport = transport or context.transport or FilesystemTransport()
    if not ingestor.accepts(request.role, request.path, request.mode):
        raise PluginFailure(
            f"{ingestor.label} cannot {request.mode} a {request.role!r} element "
            f"({Path(request.path).name})"
        )
    local = transport.ensure_local(Path(request.path))
    request = replace(request, path=local)
    merged = merge_settings(
        ingestor.default_settings(),
        settings,
        schema=ingestor.settings_schema(),
        plugin=ingestor.name,
    )
    try:
        stamp = ingestor.ingest(request, context.with_settings(merged.values))
    except PluginFailure:
        raise
    except Exception as exc:
        raise PluginFailure(
            f"{ingestor.label} could not bring in {local.name}: {exc}", traceback.format_exc()
        ) from exc
    if not isinstance(stamp, InputStamp):
        raise PluginFailure(f"{ingestor.label} did not return an input stamp")
    if (stamp.publish_version_id, stamp.number) != (request.publish_version_id, request.number):
        raise PluginFailure(
            f"{ingestor.label} stamped {stamp.publish_version_id} v{stamp.number}, "
            f"expected {request.publish_version_id} v{request.number}"
        )
    return stamp
