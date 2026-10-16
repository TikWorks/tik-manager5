"""TM5 plugin API v1: validators, extractors, ingestors, hooks, extensions, their discovery
and their runner.

This package is engine side: standard library only, never imports Qt or a
DCC module. DCC-specific plugins live in the bridge and subclass these bases.
It keeps Python 3.9 syntax at runtime because the bridge imports it inside DCCs.
"""

from tik_manager5.plugins.api import (
    HOOK_RECORD_KINDS,
    HOOK_STAGES,
    KINDS,
    PLUGIN_API_VERSION,
    Extension,
    ExtensionContext,
    ExtractedElement,
    Extractor,
    Hook,
    HookEvent,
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
    Veto,
)
from tik_manager5.plugins.builtin import SceneCopy
from tik_manager5.plugins.dcc import (
    BaseDccHandler,
    DccHandler,
    FilesystemTransport,
    FrameRanges,
    SceneHandler,
    Transport,
)
from tik_manager5.plugins.folders import (
    PLUGIN_PATH_ENV,
    PluginFolder,
    default_plugin_folders,
    load_plugin_folders,
    load_plugins,
    plugin_folders,
)
from tik_manager5.plugins.hooks import HookOutcome, Hooks, hook_pins, load_hooks
from tik_manager5.plugins.ingest import (
    MATCHES,
    bundle_extensions,
    ingestor_entry,
    rank_ingestors,
)
from tik_manager5.plugins.registry import (
    ENTRY_POINT_GROUP,
    PluginInfo,
    PluginLoadError,
    PluginRegistry,
)
from tik_manager5.plugins.runner import (
    ExtractionOutcome,
    PublishRunner,
    PublishRunResult,
    ValidationReport,
    run_ingest,
)
from tik_manager5.plugins.settings import MergedSettings, Setting, SettingsWarning, merge_settings

__all__ = [
    "PLUGIN_API_VERSION",
    "KINDS",
    "Plugin",
    "Validator",
    "Extractor",
    "Ingestor",
    "Hook",
    "HookEvent",
    "Veto",
    "HOOK_RECORD_KINDS",
    "HOOK_STAGES",
    "Hooks",
    "HookOutcome",
    "hook_pins",
    "load_hooks",
    "Extension",
    "ExtensionContext",
    "PluginContext",
    "ValidationState",
    "ValidationResult",
    "ExtractedElement",
    "IngestRequest",
    "InputStamp",
    "PluginFailure",
    "PluginSkipped",
    "SceneHandler",
    "DccHandler",
    "BaseDccHandler",
    "FrameRanges",
    "Transport",
    "FilesystemTransport",
    "Setting",
    "SettingsWarning",
    "MergedSettings",
    "merge_settings",
    "ENTRY_POINT_GROUP",
    "PluginInfo",
    "PluginLoadError",
    "PluginRegistry",
    "PublishRunner",
    "PublishRunResult",
    "ValidationReport",
    "ExtractionOutcome",
    "run_ingest",
    "MATCHES",
    "bundle_extensions",
    "ingestor_entry",
    "rank_ingestors",
    "PLUGIN_PATH_ENV",
    "PluginFolder",
    "plugin_folders",
    "default_plugin_folders",
    "load_plugin_folders",
    "load_plugins",
    "SceneCopy",
]
