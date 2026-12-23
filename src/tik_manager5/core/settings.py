"""What Tik Manager 4's Settings dialog holds, the scopes each setting is set at, and its checks.

TM4 keeps settings in three places: the user's own files (common folder, viewers), the
project (preview settings, category and metadata definitions) and the commons folder
shared by every project (the same definitions, users, tracker platforms). TM5 keeps the
same three scopes, nearest first (decision 0011):

1. **user**: this person on this machine, a JSON file (``tik_manager5.engine.settings``);
2. **project**: ``setting.<section>.<key>`` annotations on the project record;
3. **studio**: the same annotations on the studio record, in the studio folder's own store
   (TM4's commons folder);

then the built-in default. Project and studio settings are records, so they are never
edited in place: a change is a newer annotation and the latest change wins
(schema.md, Annotations); a null value unsets the key there and it inherits again.

A *section* holds either fixed keys, each declared here with its type and default
(``preview``), or *definitions*: keys the studio names, each with an object value
(``categories``: ``{"Groom": {"type": "asset", "archived": false}}``). Definitions merge
key by key across the scopes, so a project can add one category to the studio's list.

This module needs no index: names, declarations and value checks only.
"""

from __future__ import annotations

import dataclasses
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from tik_manager5.core import forms
from tik_manager5.core import metadata as md
from tik_manager5.core.errors import TikError

__all__ = [
    "FIELD_PREFIX",
    "SCOPES",
    "SECTIONS",
    "CATEGORY_TYPES",
    "TM4_CATEGORIES",
    "TM4_CATEGORY_PLUGINS",
    "InvalidSetting",
    "LOCALIZATION_POLICIES",
    "PROJECT_SCOPES",
    "check_bookmarks",
    "Section",
    "SettingDef",
    "check_value",
    "field_for",
    "is_setting_field",
    "section",
    "split_field",
    "default_categories",
    "default_metadata_definitions",
    "category_names",
    "ticked_categories",
]

#: An annotation field ``setting.<section>.<key>`` holds one project or studio setting.
FIELD_PREFIX = "setting."

#: Nearest first. ``default`` (built in) is the last source but not a scope one sets.
SCOPES = ("user", "project", "studio")

#: TM4's ``defaults/category_definitions.json``, in its order: name -> type ("" for any).
#: ``Garbage`` ships archived (hidden from TM4's New Task), but TM4's ``main`` task still
#: gets it, since TM4 lists every definition key; TM5 does the same.
TM4_CATEGORIES: dict[str, str] = {
    "Model": "asset",
    "Assembly": "asset",
    "LookDev": "asset",
    "Rig": "asset",
    "Animation": "shot",
    "Layout": "shot",
    "Lighting": "shot",
    "Fx": "shot",
    "Comp": "shot",
    "Temp": "",
    "Garbage": "",
}

#: A category's type: what TM4's New Task offers it for. "" offers it everywhere.
CATEGORY_TYPES = ("", "asset", "shot")
#: A category's publish contract (decision 0012), as TM4's category definitions hold it:
#: the validators a publish of the category must run and the extracts it writes, in order,
#: by plugin name. A category without them runs every loaded plugin.
CATEGORY_PLUGIN_LISTS = ("validations", "extracts")
#: A category's display name (the key stays stable for existing tasks) and description.
CATEGORY_TEXT = ("label", "description")

_SECTION_NAME = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


class InvalidSetting(TikError, ValueError):
    """A setting name, scope or value the rules refuse."""


@dataclass(frozen=True)
class SettingDef:
    """One fixed key. ``type`` is one of TM4's metadata types, or ``path`` (a folder) or
    ``file`` (an executable): both text, shown with a browse button."""

    section: str
    key: str
    type: str
    default: Any
    label: str
    help: str = ""
    choices: tuple[str, ...] = ()
    #: The DCCs that use this key; empty: every DCC (TM5-152). The hub greys out a key the
    #: attached DCC does not use, so no setting looks as if it did something it does not.
    dccs: tuple[str, ...] = ()
    #: Range, decimals, placeholder, required and visible_if (``tik_manager5.core.forms``,
    #: TM5-165): the same rules plugin options and metadata definitions declare.
    rules: forms.Rules = forms.Rules()

    @property
    def value_type(self) -> str:
        return "string" if self.type in ("path", "file") else self.type

    def check(self, value: Any) -> Any:
        definition = md.MetadataDefinition(self.key, self.value_type, self.default, self.choices)
        try:
            value = md.check_value(self.key, value, {self.key: definition})
        except md.InvalidMetadata as exc:
            raise InvalidSetting(f"{self.section}.{exc}") from None
        problem = self.rules.problem(value)
        if problem:
            raise InvalidSetting(f"{self.section}.{self.key} {problem}")
        return value

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "key": self.key,
            "type": self.type,
            "default": self.default,
            "label": self.label,
            "help": self.help,
        }
        if self.choices:
            out["choices"] = list(self.choices)
        if self.dccs:
            out["dccs"] = list(self.dccs)
        out.update(self.rules.to_dict())
        return out


@dataclass(frozen=True)
class Section:
    """A group of settings: fixed ``keys``, or definitions (``definitions=True``)."""

    name: str
    label: str
    scopes: tuple[str, ...]
    help: str = ""
    keys: tuple[SettingDef, ...] = field(default=())
    definitions: bool = False

    def key(self, key: str) -> SettingDef | None:
        return next((k for k in self.keys if k.key == key), None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "help": self.help,
            "scopes": list(self.scopes),
            "definitions": self.definitions,
            "keys": [k.to_dict() for k in self.keys],
        }


def _keys(section: str, rows: list[tuple]) -> tuple[SettingDef, ...]:
    return tuple(SettingDef(section, *row) for row in rows)


_GENERAL = _keys(
    "general",
    [
        (
            "studio_folder",
            "path",
            "",
            "Studio folder",
            "The folder every project of the studio shares (TM4's Common Folder): studio "
            "settings and templates live there. TIK_STUDIO names one when this is empty.",
        ),
        (
            "user_templates",
            "path",
            "",
            "Project templates folder",
            "Where Save as Template writes your project structure templates. Empty uses the "
            "default folder next to your settings.",
        ),
        (
            "scene_templates",
            "path",
            "",
            "Scene templates folder",
            "Your own scene files to start works from (Work from Template): lighting rigs, "
            "comp scripts. The project's .tik/templates/scenes and the studio's "
            "templates/scenes come first. Empty uses scene_templates next to your settings.",
        ),
        (
            "log_level",
            "combo",
            "info",
            "Log level",
            "How much the hub, the sidecar and each DCC write to their log files (Help > "
            "Show Log Folder). debug is for chasing a problem; it writes a lot.",
            ("debug", "info", "warning", "error"),
        ),
    ],
)

_UPDATES = _keys(
    "updates",
    [
        (
            "check",
            "boolean",
            False,
            "Check for updates",
            "Off by default: nothing is fetched from the network unless this is on. Studios "
            "that work offline leave it off.",
        ),
        (
            "automatic",
            "boolean",
            False,
            "Check when the hub starts",
            "Also check at most once a day when the standalone hub starts (only when the "
            "check is on). The result shows in the status bar; nothing pops up.",
        ),
        (
            "channel",
            "combo",
            "stable",
            "Channel",
            "stable: releases only. beta: pre-releases too.",
            ("stable", "beta"),
        ),
        (
            "feed",
            "string",
            "",
            "Feed",
            "Where to look: empty for Tik Manager's public releases, an https:// URL of the "
            "studio's own feed, or a feed file in the studio folder (no network at all).",
        ),
        (
            "pinned",
            "string",
            "",
            "Approved version",
            "The version the studio rolls out (for example 5.1.2). The hub offers this one, "
            "and no other, whatever newer releases exist.",
        ),
    ],
)

_HELP = _keys(
    "help",
    [
        (
            "docs_url",
            "string",
            "",
            "Documentation",
            "Help > Documentation opens this. Empty opens Tik Manager's own documentation; "
            "a studio can point it at its own wiki.",
        ),
        (
            "issues_url",
            "string",
            "",
            "Report a problem",
            "Help > Report a Problem opens this. Empty opens Tik Manager's issue tracker; a "
            "studio can point it at its own support desk.",
        ),
        (
            "support_link",
            "boolean",
            True,
            "Show the support link",
            "Help > Support Tik Manager (a link to the project's donation page). It only "
            "ever appears in the Help menu; a studio can turn it off.",
        ),
    ],
)

_VIEWER_HELP = "Opens these files from the hub. Empty uses the program your system opens them with."
_VIEWERS = _keys(
    "viewers",
    [
        ("alembic_viewer", "file", "", "Alembic viewer", _VIEWER_HELP),
        ("usd_viewer", "file", "", "USD viewer", _VIEWER_HELP),
        ("fbx_viewer", "file", "", "FBX viewer", _VIEWER_HELP),
        ("image_viewer", "file", "", "Image viewer", _VIEWER_HELP),
        ("sequence_viewer", "file", "", "Image sequence viewer", _VIEWER_HELP),
        ("video_player", "file", "", "Video player", _VIEWER_HELP),
    ],
)

# TM4's ``defaults/preview_settings.json``, its keys in snake case, in its dialog's order.
_PREVIEW = _keys(
    "preview",
    [
        (
            "thumbnail_resolution",
            "vector2Int",
            [220, 124],
            "Thumbnail resolution",
            "The size thumbnails are captured and saved at. A bigger one, such as 960 x 540, is "
            "sharper in the details panel, but every version takes more space.",
        ),
        (
            "thumbnail_display_ratio",
            "combo",
            "16:9",
            "Thumbnail display ratio",
            "The frame the hub shows a version's thumbnail in. The whole image always shows "
            '(letterboxed); "as captured" frames it at its own shape.',
            ("16:9", "4:3", "1:1", "1.85:1", "2:1", "2.39:1", "as captured"),
        ),
        ("resolution", "vector2Int", [1920, 1080], "Resolution", "The playblast's size."),
        ("resolution_percentage", "integer", 100, "Resolution percentage"),
        (
            "format",
            "combo",
            "video",
            "Format",
            "video: the playblast's images are converted to a video (when Convert after "
            "playblast is on). image: only the images are kept.",
            ("video", "image"),
        ),
        (
            "codec",
            "combo",
            "h264",
            "Video codec",
            "The converted video's codec: h264 (.mp4, plays everywhere), h265 (.mp4, "
            "smaller) or prores (.mov, for editorial).",
            ("h264", "h265", "prores"),
        ),
        ("quality", "integer", 100, "Quality"),
        (
            "crf_value",
            "integer",
            23,
            "CRF value",
            "Compression of the converted video: lower is better and bigger (0-51).",
        ),
        ("post_conversion", "boolean", True, "Convert after playblast"),
        (
            "ffmpeg_path",
            "file",
            "",
            "ffmpeg path",
            "The ffmpeg that converts previews to mp4. Empty: TIK_FFMPEG, then PATH.",
        ),
        ("percent", "integer", 100, "Viewport percent"),
        (
            "display_appearance",
            "combo",
            "smoothShaded",
            "Display appearance",
            "",
            ("smoothShaded", "wireframe", "flatShaded", "boundingBox", "points"),
        ),
        ("display_textures", "boolean", True, "Display textures"),
        ("polygon_only", "boolean", True, "Polygons only"),
        ("wire_on_shaded", "boolean", False, "Wireframe on shaded"),
        ("use_default_material", "boolean", False, "Use default material"),
        ("show_grid", "boolean", False, "Show grid"),
        ("clear_selection", "boolean", True, "Clear selection"),
        ("show_frame_number", "boolean", True, "Show frame number"),
        ("show_frame_range", "boolean", True, "Show frame range"),
        ("show_fps", "boolean", True, "Show FPS"),
        ("show_scene_name", "boolean", False, "Show scene name"),
        ("show_category", "boolean", False, "Show category"),
        ("display_field_chart", "boolean", False, "Field chart"),
        ("display_gate_mask", "boolean", False, "Gate mask"),
        ("display_film_gate", "boolean", False, "Film gate"),
        ("display_film_origin", "boolean", False, "Film origin"),
        ("display_film_pivot", "boolean", False, "Film pivot"),
        ("display_resolution", "boolean", False, "Resolution gate"),
        ("display_safe_action", "boolean", False, "Safe action"),
        ("display_safe_title", "boolean", False, "Safe title"),
        (
            "viewport_as_it_is",
            "boolean",
            False,
            "Viewport as it is",
            "Keep the artist's viewport instead of the options above.",
        ),
        (
            "huds_as_it_is",
            "boolean",
            False,
            "HUDs as they are",
            "Keep the artist's HUDs instead of the options above.",
        ),
    ],
)

#: Preview keys only Maya's playblast reads (TM4's were Maya's too); the rest every DCC's
#: preview extractor reads (``tik_bridge.plugins._preview``).
_MAYA_ONLY_PREVIEW = {
    "quality",
    "percent",
    "display_appearance",
    "display_textures",
    "polygon_only",
    "wire_on_shaded",
    "use_default_material",
    "show_grid",
    "clear_selection",
    "show_frame_number",
    "show_frame_range",
    "show_fps",
    "show_scene_name",
    "show_category",
    "display_field_chart",
    "display_gate_mask",
    "display_film_gate",
    "display_film_origin",
    "display_film_pivot",
    "display_resolution",
    "display_safe_action",
    "display_safe_title",
    "viewport_as_it_is",
    "huds_as_it_is",
}
_PREVIEW = tuple(
    dataclasses.replace(k, dccs=("maya",)) if k.key in _MAYA_ONLY_PREVIEW else k for k in _PREVIEW
)

#: TM4's preview dialog limits and its ``disables`` (TM5-165): what each key allows, and the
#: keys that only show while they still apply. A hidden key keeps its value.
_VIDEO = ({"key": "format", "equals": "video"}, {"key": "post_conversion", "equals": True})
_OWN_VIEWPORT = {"key": "viewport_as_it_is", "equals": False}
_OWN_HUDS = {"key": "huds_as_it_is", "equals": False}
_PREVIEW_RULES: dict[str, forms.Rules] = {
    "thumbnail_resolution": forms.rules_from(minimum=16, maximum=4096),
    "resolution": forms.rules_from(minimum=16, maximum=16384),
    "resolution_percentage": forms.rules_from(minimum=1, maximum=400),
    "quality": forms.rules_from(minimum=0, maximum=100),
    "percent": forms.rules_from(minimum=1, maximum=100),
    "crf_value": forms.rules_from(minimum=0, maximum=51, visible_if=_VIDEO),
    "codec": forms.rules_from(visible_if=_VIDEO),
    "ffmpeg_path": forms.rules_from(placeholder="Empty: TIK_FFMPEG, then ffmpeg on PATH"),
    **{
        key: forms.rules_from(visible_if=_OWN_VIEWPORT)
        for key in (
            "display_appearance",
            "display_textures",
            "polygon_only",
            "wire_on_shaded",
            "use_default_material",
            "show_grid",
            "display_field_chart",
            "display_gate_mask",
            "display_film_gate",
            "display_film_origin",
            "display_film_pivot",
            "display_resolution",
            "display_safe_action",
            "display_safe_title",
        )
    },
    **{
        key: forms.rules_from(visible_if=_OWN_HUDS)
        for key in (
            "show_frame_number",
            "show_frame_range",
            "show_fps",
            "show_scene_name",
            "show_category",
        )
    },
}
_PREVIEW = tuple(
    dataclasses.replace(k, rules=_PREVIEW_RULES[k.key]) if k.key in _PREVIEW_RULES else k
    for k in _PREVIEW
)

_PUBLISH = _keys(
    "publish",
    [
        (
            "stable_paths",
            "combo",
            "live_promoted",
            "Stable paths",
            "Keep LIVE (and PROMOTED) folders next to the versioned publish folders, for "
            "programs that only know file paths. Each holds links to the live version's "
            "files (a USD stub for USD), rewritten whenever live or promoted moves.",
            ("none", "live", "live_promoted"),
        ),
        (
            "auto_live",
            "combo",
            "always",
            "Move live on publish",
            "always: every publish becomes live. clean: only a publish with no ignored "
            "check becomes live; set one live by hand otherwise.",
            ("always", "clean"),
        ),
        (
            "write_protect",
            "boolean",
            True,
            "Read-only publish files",
            "Make every file of a publish version read-only once it is hashed (TM4's write"
            " protect, for every file of a folder too), so no DCC or script saves over it by"
            " mistake. tik verify lists packages that became writable again.",
        ),
        (
            "omitted_closes",
            "boolean",
            False,
            "Omitted items are closed",
            "Refuse new works, work versions and publishes under an omitted task or work, or"
            " on an omitted publish, with a sentence saying who omitted it. Off: omitting"
            " only marks and hides it.",
        ),
        (
            "tracker_statuses",
            "string",
            "",
            "Statuses artists may set",
            "The production tracker statuses a publish may move its task to, separated by ;"
            " (Kitsu, Flow and ftrack names). Empty offers every status the tracker lets"
            " artists set, except approval ones (approved, final, done, complete, closed),"
            " which stay with supervisors.",
        ),
        (
            "work_version_ingest",
            "combo",
            "warn",
            "Bring in work versions",
            "warn: Import and Reference of a work version are allowed after a warning, and "
            "tracked as unprotected inputs. forbid: only publishes can be brought in.",
            ("warn", "forbid"),
        ),
        (
            "notes_required",
            "combo",
            "off",
            "Notes are required",
            "off: notes are optional. publish: every publish needs notes (the hub, the DCC "
            "and the engine refuse one without). always: every new work version too (Save "
            "New Work, New Version, Ingest Version, files copied in).",
            ("off", "publish", "always"),
        ),
        (
            "notes_min_length",
            "integer",
            1,
            "Shortest notes",
            "When notes are required: the fewest characters a note must have.",
        ),
    ],
)

_REVIEW = _keys(
    "review",
    [
        (
            "self_approve",
            "boolean",
            False,
            "Allow approving your own work",
            "Off: someone else approves your versions. On: you may approve them yourself, "
            "and they appear in your To review list too (a one-person project).",
        ),
        (
            "approve_promotes",
            "boolean",
            False,
            "Approve promotes a publish version",
            "Approving a publish version also promotes it, when the reviewer may promote.",
        ),
    ],
)

_CHECK_CHOICES = ("warn", "block", "off")
_CHECKS = _keys(
    "checks",
    [
        (
            "fps",
            "combo",
            "warn",
            "Frame rate",
            "Before a save, increment, ingest or new work: warn when the scene's fps differs "
            "from the metadata, block the save until it is fixed, or do not check.",
            _CHECK_CHOICES,
        ),
        (
            "frame_range",
            "combo",
            "warn",
            "Frame range",
            "The scene's frame range against the metadata's start and end frames, widened "
            "by the handles (playback) and the rolls (animation).",
            _CHECK_CHOICES,
        ),
        (
            "dcc_version",
            "combo",
            "warn",
            "Application version",
            "The running application against the version the metadata pins (dcc_versions, "
            "or TM4's <dcc>_version keys): 2025, 2025.* or >=20.5,<21.",
            _CHECK_CHOICES,
        ),
    ],
)

_PATHS_HELP = (
    "Where the projects root is on {os}: every path it is mounted at, separated by ;"
    " (a drive letter, a UNC share, a mount). The first that exists on this machine is"
    " used; scenes saved under any of them open here, and the open scene is recognised"
    " wherever the project is mounted."
)
_PATHS = _keys(
    "paths",
    [
        ("windows", "string", "", "Windows", _PATHS_HELP.format(os="Windows")),
        ("linux", "string", "", "Linux", _PATHS_HELP.format(os="Linux")),
        ("darwin", "string", "", "macOS", _PATHS_HELP.format(os="macOS")),
    ],
)

_ACCESS = _keys(
    "access",
    [
        (
            "mode",
            "combo",
            "open",
            "Access mode",
            "open: nothing is refused, every change is still attributed (personal projects, "
            "solo work). guardrails: roles, grants and ownership rules are checked on every "
            "machine; it prevents mistakes, not malice. enforced: only the studio's gateway "
            "or server writes. The studio's mode is a floor: a project can raise it, never "
            "lower it.",
            ("open", "guardrails", "enforced"),
        ),
        (
            "newcomer_role",
            "string",
            "artist",
            "Newcomers' role",
            "The role of someone whose login the studio does not know yet: artist lets "
            "everyone who can reach the studio folder work; observer lets them look and ask "
            "for access.",
        ),
        (
            "member_role",
            "string",
            "artist",
            "Members' role",
            "The role every studio person has in the studio's projects unless a grant says "
            "otherwise.",
        ),
    ],
)

#: The studio's and the project's localization policy (decision 0014): whether artists may
#: work in a Local Cache Folder and send only what is needed to the studio.
LOCALIZATION_POLICIES = ("off", "optional", "default_on", "required")
_LOCALIZATION = _keys(
    "localization",
    [
        (
            "policy",
            "combo",
            "off",
            "Localization",
            "off: every file is saved in the project folder. optional: each artist may "
            "turn on Localization for this project. default_on: on unless the artist turns "
            "it off. required: on for everyone. On a plain share this is honoured by every "
            "Tik Manager client but cannot be forced.",
            LOCALIZATION_POLICIES,
        ),
        (
            "cache_works",
            "boolean",
            True,
            "Cache Work Files",
            "Work versions may be saved in the artist's Local Cache Folder and sent to the "
            "studio later. Their records and thumbnails go to the studio at once.",
        ),
        (
            "cache_publishes",
            "boolean",
            False,
            "Cache Publish Files",
            "Publish versions may stay on the artist's machine until sent (TM4's Cache "
            "Publish Files). Live, Promote and tracker posts wait until the package arrives.",
        ),
        (
            "publish_staging",
            "combo",
            "local_then_send",
            "Publish staging",
            "local_then_send: a publish is extracted on the artist's machine and recorded "
            "only once the whole package is at the studio and verified. direct: extracted "
            "straight into the project folder.",
            ("local_then_send", "direct"),
        ),
        (
            "send_source_on_publish",
            "boolean",
            True,
            "Send source on publish",
            "Send the work version a publish was made from to the studio with it.",
        ),
        (
            "auto_send_latest",
            "boolean",
            False,
            "Auto-send latest",
            "Send each work's newest work version to the studio in the background.",
        ),
        (
            "send_on_close",
            "boolean",
            True,
            "Send on close",
            "When a DCC closes, send what the artist saved there and never sent, for up to "
            "half a minute; the hub finishes the rest in the background.",
        ),
        (
            "send_when_idle_minutes",
            "integer",
            0,
            "Send when idle (minutes)",
            "The hub sends every unsent version of the artist's once nobody has used it "
            "for this many minutes. 0: never.",
        ),
        (
            "max_unsent_days",
            "integer",
            0,
            "Warn after days unsent",
            "Warn the artist when a work version has stayed only on their machine this "
            "many days. 0: never.",
        ),
    ],
)

_ROOT_HELP = (
    "The folder Set Project lists projects from on {os} (TM4's Set Project folder). "
    "Empty: the studio's, else the folder of the last project opened."
)
_PROJECTS = _keys(
    "projects",
    [
        ("root_windows", "path", "", "Projects root on Windows", _ROOT_HELP.format(os="Windows")),
        ("root_linux", "path", "", "Projects root on Linux", _ROOT_HELP.format(os="Linux")),
        ("root_darwin", "path", "", "Projects root on macOS", _ROOT_HELP.format(os="macOS")),
        (
            "bookmarks",
            "list",
            [],
            "Bookmarked projects",
            "The projects Set Project lists on its right. Each is a project folder; one "
            "shared from the hub also keeps the project's id, so it is found again after "
            "a move.",
        ),
    ],
)

#: The artist's own localization choices on this machine (TM4's Localization settings),
#: clamped by the project's or studio's policy.
_LOCAL_CACHE = _keys(
    "local_cache",
    [
        (
            "enabled",
            "boolean",
            False,
            "Localization",
            "Work in a Local Cache Folder on this machine and send only what is needed to "
            "the studio. The project's policy may turn it on or off for you.",
        ),
        (
            "cache_folder",
            "path",
            "",
            "Local Cache Folder",
            "Where local work is kept, one folder per project. Empty uses the default "
            "folder on this machine. Never a project, studio or Dropbox/Drive folder.",
        ),
        ("cache_works", "boolean", True, "Cache Work Files", "Save work versions locally."),
        (
            "cache_publishes",
            "boolean",
            False,
            "Cache Publish Files",
            "Keep publish versions on this machine until sent, when the project allows it.",
        ),
        (
            "projects",
            "dict",
            {},
            "Projects",
            "Localization per project, by project id: true or false. A project not listed "
            "follows the switch above.",
        ),
        (
            "pull_on_open",
            "boolean",
            True,
            "Make available before opening",
            "Copy a scene into the Local Cache Folder before opening it, so it is not "
            "opened over a VPN.",
        ),
        (
            "cache_limit_gb",
            "integer",
            0,
            "Cache limit (GB)",
            "Free Local Space keeps the folder under this size, removing the least "
            "recently used copies that are safe at the studio. 0: no limit.",
        ),
    ],
)

#: Every project-level section is set at both scopes (TM5-172): the studio's value is the
#: default for each project, the project's own on top. Declare new ones with these.
PROJECT_SCOPES = ("project", "studio")

#: The grey text an empty field shows: what empty means for it (TM5-165).
_PLACEHOLDERS = {
    ("general", "studio_folder"): "Empty: the folder TIK_STUDIO names",
    ("general", "user_templates"): "Empty: templates next to your settings",
    ("general", "scene_templates"): "Empty: scene_templates next to your settings",
    ("paths", "windows"): r"P:\Projects;\\server\projects",
    ("paths", "linux"): "/mnt/projects;/net/server/projects",
    ("paths", "darwin"): "/Volumes/projects",
    ("projects", "root_windows"): "Empty: next to the last project opened",
    ("projects", "root_linux"): "Empty: next to the last project opened",
    ("projects", "root_darwin"): "Empty: next to the last project opened",
}
_GENERAL, _PATHS, _PROJECTS = (
    tuple(
        dataclasses.replace(
            k, rules=forms.rules_from(placeholder=_PLACEHOLDERS.get((k.section, k.key), ""))
        )
        for k in keys
    )
    for keys in (_GENERAL, _PATHS, _PROJECTS)
)
_VIEWERS = tuple(
    dataclasses.replace(
        k, rules=forms.rules_from(placeholder="Empty: the program your system uses")
    )
    for k in _VIEWERS
)

#: Every section, in the order the hub's Settings window lists them.
SECTIONS: dict[str, Section] = {
    s.name: s
    for s in (
        Section(
            "general",
            "General",
            ("user",),
            "Where your studio's shared settings and your templates are.",
            _GENERAL,
        ),
        Section(
            "viewers",
            "Viewers",
            ("user", "studio"),
            "Programs that open published files from the hub, by file type. The studio's "
            "are everyone's default; your own come first (TM5-172).",
            _VIEWERS,
        ),
        Section(
            "projects",
            "Projects",
            ("user", "studio"),
            "Where Set Project looks for projects on each OS, and the projects it "
            "bookmarks (TM4's user_defaults.json). The studio's are read live, so a "
            "change reaches everyone; yours come first, and clearing your bookmarks keeps "
            "them cleared.",
            _PROJECTS,
        ),
        Section(
            "paths",
            "Path Roots",
            ("user", "project", "studio"),
            "The projects root as each OS sees it (decision 0014). The studio and the "
            "project list the shared mounts; your own setting adds this machine's.",
            _PATHS,
        ),
        Section(
            "preview",
            "Preview",
            PROJECT_SCOPES,
            "Thumbnails and playblasts (TM4's preview settings). DCCs read them when they "
            "save a thumbnail or make a playblast.",
            _PREVIEW,
        ),
        Section(
            "checks",
            "Scene Checks",
            PROJECT_SCOPES,
            "What is checked before a save, increment, ingest, new work or open (TM4's "
            "metadata pre-checks): warn, block until fixed, or off.",
            _CHECKS,
        ),
        Section(
            "publish",
            "Publishing",
            PROJECT_SCOPES,
            "How publishes become live, and the stable LIVE and PROMOTED folders.",
            _PUBLISH,
        ),
        Section(
            "review",
            "Review",
            PROJECT_SCOPES,
            "Who may approve a version sent for review, and what an approval does.",
            _REVIEW,
        ),
        Section(
            "categories",
            "Categories",
            PROJECT_SCOPES,
            "The categories New Task offers. One ticked by default comes ticked in new tasks "
            "of its type: asset tasks, shot tasks, or any. The others are there to tick by "
            "hand. Archived ones are not offered.",
            definitions=True,
        ),
        Section(
            "metadata",
            "Metadata",
            PROJECT_SCOPES,
            "The metadata keys the project knows: each key's type, the value it starts "
            "with, and its choices.",
            definitions=True,
        ),
        Section(
            "access",
            "Access",
            ("project", "studio"),
            "Who may change what (decision 0013): the access mode and the roles of people "
            "the studio has not given one.",
            _ACCESS,
        ),
        Section(
            "roles",
            "Roles",
            ("project", "studio"),
            "Roles the studio adds to the presets (observer, artist, lead, admin, owner, "
            "external), or presets it changes: each a label and the capabilities it holds, "
            "such as supervisor = lead + promote.",
            definitions=True,
        ),
        Section(
            "plugin_approval",
            "Plugin approval",
            ("studio",),
            "The studio and project plugin files that may run (TM5-125): each by its "
            "sha256, with the file it was approved as. Outside access mode open no other "
            "studio or project plugin is imported, so nobody can plant one that runs on "
            "every machine. tik studio approve-plugins approves them in bulk.",
            definitions=True,
        ),
        Section(
            "plugins",
            "Plugin Settings",
            PROJECT_SCOPES,
            "Each validator's and extractor's settings for every publish here: the "
            "studio's, then the project's on top. A category's own settings, metadata a "
            "setting follows, and the artist's edit in the Publish window come after.",
            definitions=True,
        ),
        Section(
            "launch",
            "Launch Profiles",
            ("project", "studio"),
            "How the hub starts each DCC for this project: the version it must be, the "
            "environment, extra paths and arguments. The studio's profiles, then the "
            "project's of the same name in their place. The profile named after a DCC "
            "(maya) is the one Open uses.",
            definitions=True,
        ),
        Section(
            "local_cache",
            "Localization",
            ("user",),
            "Work locally and send only what is needed to the studio (decision 0014).",
            _LOCAL_CACHE,
        ),
        Section(
            "localization",
            "Localization Policy",
            PROJECT_SCOPES,
            "Whether artists may work in a Local Cache Folder, and what goes local "
            "(decision 0014).",
            _LOCALIZATION,
        ),
        Section(
            "updates",
            "Updates",
            ("user", "studio"),
            "The update check: off unless turned on. The studio can choose the channel, "
            "its own feed and the version it approves.",
            _UPDATES,
        ),
        Section(
            "help",
            "Help and Support",
            ("user", "studio"),
            "Where Help > Documentation and Report a Problem go, and the support link.",
            _HELP,
        ),
    )
}


def section(name: str) -> Section:
    found = SECTIONS.get(name)
    if found is None:
        raise InvalidSetting(f"unknown settings section {name!r}")
    return found


# Fields ------------------------------------------------------------------------------------
def field_for(section_name: str, key: str) -> str:
    """The annotation field of a setting: ``setting.<section>.<key>``."""
    section(section_name)
    md.check_key(key)
    return f"{FIELD_PREFIX}{section_name}.{key}"


def split_field(field_name: Any) -> tuple[str, str] | None:
    """(section, key) of a ``setting.<section>.<key>`` field, else None. The section is a
    plain name; the key is everything after it (a category may hold a dot)."""
    if not isinstance(field_name, str) or not field_name.startswith(FIELD_PREFIX):
        return None
    rest = field_name[len(FIELD_PREFIX) :]
    name, sep, key = rest.partition(".")
    if not sep or not key or not _SECTION_NAME.match(name):
        return None
    return name, key


def is_setting_field(field_name: Any) -> bool:
    return split_field(field_name) is not None


# Values ------------------------------------------------------------------------------------
def check_value(section_name: str, key: str, value: Any, scope: str) -> Any:
    """The value to store for a setting at ``scope``; null is never passed here (it unsets).

    Raises ``InvalidSetting`` for an unknown section or key, a scope the section is not
    set at, or a value of the wrong type.
    """
    if scope not in SCOPES:
        raise InvalidSetting(f"scope must be one of {', '.join(SCOPES)}")
    sec = section(section_name)
    if scope not in sec.scopes:
        where = " or ".join(sec.scopes)
        raise InvalidSetting(f"{sec.label} settings are set for the {where}, not the {scope}")
    if value is None:
        raise InvalidSetting("a setting's value cannot be null (unset it instead)")
    if sec.definitions:
        key = md.check_key(key)
        if section_name == "categories":
            return _check_category(key, value)
        if section_name == "plugins":
            return _check_plugin_settings(key, value)
        if section_name == "roles":
            return _check_role(key, value)
        if section_name == "plugin_approval":
            return _check_plugin_approval(key, value)
        if section_name == "launch":
            return _check_launch_profile(key, value)
        return _check_metadata_definition(key, value)
    definition = sec.key(key)
    if definition is None:
        raise InvalidSetting(f"{sec.label} has no setting {key!r}")
    checked = definition.check(value)
    if (section_name, key) == ("projects", "bookmarks"):
        return check_bookmarks(checked)
    return checked


def check_bookmarks(value: Any) -> list[Any]:
    """Bookmarked projects: each a folder path, or ``{"path", "project_id"}`` (the id finds
    the project again after a move). Kept in order, without repeats."""
    if not isinstance(value, list):
        raise InvalidSetting("projects.bookmarks must be a list")
    out: list[Any] = []
    seen: set[str] = set()
    for entry in value:
        if isinstance(entry, str):
            path = entry.strip()
            kept: Any = path
        elif isinstance(entry, Mapping) and isinstance(entry.get("path"), str):
            unknown = sorted(set(entry) - {"path", "project_id"})
            if unknown:
                raise InvalidSetting(f"a bookmark has unknown fields {', '.join(unknown)}")
            path = entry["path"].strip()
            project_id = entry.get("project_id") or ""
            if not isinstance(project_id, str):
                raise InvalidSetting("a bookmark's project_id must be text")
            kept = {"path": path, "project_id": project_id} if project_id else path
        else:
            raise InvalidSetting("a bookmark is a folder path or {path, project_id}")
        if path and path not in seen:
            seen.add(path)
            out.append(kept)
    return out


_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _check_plugin_approval(sha: str, value: Any) -> dict[str, Any]:
    if not _SHA256.match(sha):
        raise InvalidSetting(f"plugin approval: {sha[:20]!r} is not a sha256 (64 hex digits)")
    if not isinstance(value, Mapping) or not isinstance(value.get("file"), str):
        raise InvalidSetting("plugin approval: give {file, scope}")
    unknown = sorted(set(value) - {"file", "scope", "note"})
    if unknown:
        raise InvalidSetting(f"plugin approval: unknown fields {', '.join(unknown)}")
    return {k: str(value[k]) for k in ("file", "scope", "note") if k in value}


def _check_category(name: str, value: Any) -> dict[str, Any]:
    from tik_manager5.engine import naming
    from tik_manager5.engine.errors import InvalidName

    try:
        naming.check_name(name, "category name")
    except InvalidName as exc:
        raise InvalidSetting(str(exc)) from None
    if not isinstance(value, Mapping):
        raise InvalidSetting(f"category {name}: give {{type, archived}}")
    known = {"type", "archived", "ticked", "settings", *CATEGORY_PLUGIN_LISTS, *CATEGORY_TEXT}
    unknown = sorted(set(value) - known)
    if unknown:
        raise InvalidSetting(f"category {name}: unknown fields {', '.join(unknown)}")
    kind = value.get("type", "")
    if kind not in CATEGORY_TYPES:
        raise InvalidSetting(f"category {name}: type must be asset, shot or empty (any)")
    archived = value.get("archived", False)
    if not isinstance(archived, bool):
        raise InvalidSetting(f"category {name}: archived must be true or false")
    ticked = value.get("ticked", True)
    if not isinstance(ticked, bool):
        raise InvalidSetting(f"category {name}: ticked must be true or false")
    out: dict[str, Any] = {"type": kind, "archived": archived}
    if not ticked:  # ticked is the default, so only "not" is written (TM5-194)
        out["ticked"] = False
    for field_name in CATEGORY_PLUGIN_LISTS:
        if field_name not in value:
            continue
        names = value[field_name]
        if not isinstance(names, list) or not all(isinstance(n, str) and n for n in names):
            raise InvalidSetting(f"category {name}: {field_name} must be a list of plugin names")
        out[field_name] = list(dict.fromkeys(names))
    for field_name in CATEGORY_TEXT:
        if field_name in value:
            if not isinstance(value[field_name], str):
                raise InvalidSetting(f"category {name}: {field_name} must be text")
            if value[field_name].strip():
                out[field_name] = value[field_name].strip()
    if "settings" in value:
        settings = value["settings"]
        if not isinstance(settings, Mapping) or not all(
            isinstance(k, str) and k and isinstance(v, Mapping) for k, v in settings.items()
        ):
            raise InvalidSetting(
                f"category {name}: settings must be an object of plugin name: {{setting: value}}"
            )
        cleaned = {k: dict(v) for k, v in settings.items() if v}
        if cleaned:
            out["settings"] = cleaned
    return out


def _check_plugin_settings(name: str, value: Any) -> dict[str, Any]:
    """One plugin's settings: ``{setting: value}``, groups as nested objects. Which keys
    the plugin declares is checked when it runs (an unknown one is reported, not used),
    since the plugin may not be installed where the setting is written."""
    if not isinstance(value, Mapping) or not all(isinstance(k, str) and k for k in value):
        raise InvalidSetting(f"plugin {name}: give an object of setting: value")
    try:
        return json.loads(json.dumps(dict(value)))
    except (TypeError, ValueError):
        raise InvalidSetting(f"plugin {name}: values must be JSON (text, numbers, lists)") from None


def _check_role(name: str, value: Any) -> dict[str, Any]:
    """A role definition: ``{label, capabilities, description}`` (decision 0013)."""
    from tik_manager5.engine.auth import CAPABILITIES

    if name == "owner":
        raise InvalidSetting("the owner role holds everything and cannot be changed")
    if not isinstance(value, Mapping):
        raise InvalidSetting(f"role {name}: give {{label, capabilities, description}}")
    unknown = sorted(set(value) - {"label", "capabilities", "description"})
    if unknown:
        raise InvalidSetting(f"role {name}: unknown fields {', '.join(unknown)}")
    caps = value.get("capabilities", [])
    if not isinstance(caps, (list, tuple)) or not all(isinstance(c, str) for c in caps):
        raise InvalidSetting(f"role {name}: capabilities must be a list of names")
    bad = sorted(set(caps) - CAPABILITIES)
    if bad:
        raise InvalidSetting(f"role {name}: unknown capabilities {', '.join(bad)}")
    label = value.get("label", name)
    description = value.get("description", "")
    if not isinstance(label, str) or not isinstance(description, str):
        raise InvalidSetting(f"role {name}: label and description are text")
    return {
        "label": label.strip() or name,
        "capabilities": sorted(set(caps)),
        "description": description,
    }


def _check_launch_profile(name: str, value: Any) -> dict[str, Any]:
    """One launch profile (TM5-174): ``{dcc, version, env, paths, args, label}``."""
    from tik_manager5.engine.launch import check_profile

    try:
        return check_profile(name, value)
    except ValueError as exc:
        raise InvalidSetting(str(exc)) from None


def _check_metadata_definition(key: str, value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise InvalidSetting(f"metadata {key}: give {{type, default, enum}}")
    unknown = sorted(set(value) - {"type", "default", "enum", *md.RULE_FIELDS})
    if unknown:
        raise InvalidSetting(f"metadata {key}: unknown fields {', '.join(unknown)}")
    kind = value.get("type")
    if kind not in md.TYPES:
        raise InvalidSetting(f"metadata {key}: type must be one of {', '.join(md.TYPES)}")
    raw_enum = value.get("enum") or []
    if not isinstance(raw_enum, list) or not all(isinstance(e, str) and e for e in raw_enum):
        raise InvalidSetting(f"metadata {key}: choices must be a list of names")
    enum = list(dict.fromkeys(raw_enum))
    if kind == "combo" and not enum:
        raise InvalidSetting(f"metadata {key}: a combo needs its choices")
    out: dict[str, Any] = {"type": kind, "default": None}
    if enum:
        out["enum"] = enum
    try:
        rules = forms.rules_from({k: value[k] for k in md.RULE_FIELDS if k in value})
    except forms.InvalidRules as exc:
        raise InvalidSetting(f"metadata {key}: {exc}") from None
    out.update(rules.to_dict())
    default = value.get("default")
    if default is not None:
        definition = md.MetadataDefinition(key, kind, None, tuple(enum), rules)
        try:
            out["default"] = md.check_value(key, default, {key: definition})
        except md.InvalidMetadata as exc:
            raise InvalidSetting(f"metadata default: {exc}") from None
    return out


# Built-in definitions ----------------------------------------------------------------------
#: TM4's ``validations`` and ``extracts`` per category (``category_definitions.json``):
#: what a publish under the category runs, the same list in every DCC.
TM4_CATEGORY_PLUGINS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "Model": (
        (
            "forbidden_nodes",
            "locked_normals",
            "ngons",
            "overlapping_uvs",
            "shape_names",
            "turtle",
            "unique_names",
        ),
        ("source", "alembic"),
    ),
    "Assembly": (
        ("forbidden_nodes", "locked_normals", "ngons", "overlapping_uvs", "shape_names", "turtle"),
        ("source",),
    ),
    "LookDev": (("forbidden_nodes", "turtle"), ("archive", "texture_bundle")),
    "Rig": (("forbidden_nodes", "turtle"), ("source",)),
    "Animation": (("forbidden_nodes", "turtle"), ("source", "alembic", "preview")),
    "Layout": (("forbidden_nodes", "turtle"), ("source",)),
    "Lighting": (("forbidden_nodes", "turtle"), ("source",)),
    "Fx": (("forbidden_nodes", "turtle"), ("source", "alembic")),
    "Comp": ((), ("source", "render")),
    "Temp": ((), ("source",)),
    "Garbage": ((), ("source",)),
}


#: Where TM5's default categories differ from TM4's: the extracts. Rig publishes Trigger's
#: rig (``.mb``) and Rig Extras bundle (guides, Shape Joints, manifest) beside the session
#: (Arda, 2026-12-13); a DCC without those extractors leaves them out and says so.
TM5_CATEGORY_EXTRACTS: dict[str, tuple[str, ...]] = {
    "Rig": ("source", "rig", "rig_extras"),
}


def tm4_default_categories() -> dict[str, dict[str, Any]]:
    """TM4's ``defaults/category_definitions.json``: its order, types, validations and
    extracts, and ``Garbage`` archived (what a TM4 commons is compared to on import)."""
    out: dict[str, dict[str, Any]] = {}
    for name, kind in TM4_CATEGORIES.items():
        validations, extracts = TM4_CATEGORY_PLUGINS.get(name, ((), ()))
        out[name] = {
            "type": kind,
            "archived": name == "Garbage",
            "validations": list(validations),
            "extracts": list(extracts),
        }
    return out


def default_categories() -> dict[str, dict[str, Any]]:
    """TM5's default categories: TM4's (:func:`tm4_default_categories`), with the extracts
    of :data:`TM5_CATEGORY_EXTRACTS` instead where TM5 differs."""
    out = tm4_default_categories()
    for name, extracts in TM5_CATEGORY_EXTRACTS.items():
        out[name]["extracts"] = list(extracts)
    return out


def default_metadata_definitions() -> dict[str, dict[str, Any]]:
    """TM4's ``defaults/metadata.json`` as definition values."""
    out = {}
    for key, d in md.DEFAULT_DEFINITIONS.items():
        value: dict[str, Any] = {"type": d.type, "default": d.default}
        if d.enum:
            value["enum"] = list(d.enum)
        value.update(d.rules.to_dict())
        out[key] = value
    return out


def category_names(categories: Mapping[str, Any], *, kind: str | None = None) -> list[str]:
    """The live (not archived) category names, in order; with ``kind``, those of that type
    or of any type."""
    return [
        name
        for name, value in categories.items()
        if isinstance(value, Mapping)
        and not value.get("archived")
        and (kind is None or value.get("type", "") in ("", kind))
    ]


def ticked_categories(categories: Mapping[str, Any], kind: str) -> list[str]:
    """The categories a new ``kind`` (asset or shot) task starts with: the live ones of that
    type or of any, less those the studio or the project does not tick by default (TM5-194)."""
    return [n for n in category_names(categories, kind=kind) if categories[n].get("ticked", True)]
