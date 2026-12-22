"""New-plugin templates for TDs (TM5-110): ``tik plugins new validator --dcc maya``.

Each template is a working plugin, commented line by line: it loads, ``tik plugins test``
runs it, and a TD edits it from there. :func:`new_plugin` writes one into a plugin folder
scope (``studio``, ``project`` or ``user``; see ``tik_manager5.plugins.folders``), under the
folder's ``<dcc>/`` sub-folder when the plugin is for one DCC.

Standard library only.
"""

from __future__ import annotations

import json
import keyword
import re
from pathlib import Path

__all__ = ["TEMPLATE_KINDS", "TemplateError", "new_plugin", "plugin_folder_for", "render"]

#: The kinds a template exists for.
TEMPLATE_KINDS = ("validator", "extractor", "ingestor", "hook")

_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


class TemplateError(ValueError):
    """A template cannot be written (a bad name, no studio folder, the file exists)."""


_HEADER = '''"""{doc_label}: {summary}

Written by ``tik plugins new {kind}{dcc_flag}``. Tik Manager loads every ``*.py`` in this
folder when a publish runs{dcc_where}; files starting with ``_`` are skipped. Try it on
a scene with:

    tik plugins test {name} path/to/scene{ext}

See docs/source/developers_guide/plugins.md for the whole plugin API.
"""

from __future__ import annotations

from pathlib import Path

'''

_VALIDATOR = '''from tik_manager5.plugins import ValidationResult, Validator


class {cls}(Validator):
    """{summary}"""

    # The stable id: categories list it under "validations", and a publish version
    # records it. Change it and studios' settings stop finding it.
    name = "{name}"
    # What the artist reads in the Publish window.
    label = {label_literal}
    # The DCC it runs in ("*" for any).
    dcc = "{dcc}"
    # Bump it when the check changes: each publish version pins the version it ran.
    version = "1"
    # True: the artist may publish anyway, with a reason (the reason is recorded).
    ignorable = True
    # True: it also runs after every save and shows as "N issues" in the hub (TM5-108).
    # Keep fast checks under a second.
    fast = False
    # "scene" checks the open scene; "package" checks the files the extractors wrote.
    target = "scene"
    # Settings a studio, a project or a category may change (plugins.md).
    settings = {{"max_items": 100}}

    def check(self, context):
        # context.dcc is the DCC handler: context.dcc.get_scene_file() is the scene.
        # context.settings holds the merged settings, context.metadata the project's
        # (fps, frame range, resolution...).
        scene = context.dcc.get_scene_file() if context.dcc is not None else ""
        problems = self.find_problems(scene, context)
        if problems:
            return ValidationResult.failed(
                "%d things need a look." % len(problems),
                items=problems[: context.settings.get("max_items", 100)],
            )
        return ValidationResult.ok("All good.")

    def find_problems(self, scene, context):
        """The names of what is wrong; [] when nothing is."""
        return []

    # Optional: offer a Fix button. Change the scene, then check again.
    # def fix(self, context, result):
    #     ...
    #     return self.check(context)

    # Optional: offer a Select button that selects result.items in the scene.
    # def select(self, context, result):
    #     ...
'''

_EXTRACTOR = '''from tik_manager5.plugins import Extractor, PluginSkipped


class {cls}(Extractor):
    """{summary}"""

    # The stable id: categories list it under "extracts".
    name = "{name}"
    label = {label_literal}
    dcc = "{dcc}"
    version = "1"
    # The element role this writes (scene, alembic, fbx, usd, preview...). Ingestors and
    # the hub find elements by role.
    role = "{name}"
    # The file extensions it writes.
    extensions = (".txt",)
    # True: the artist may switch it off in the Publish window.
    optional = True
    # False: the output does not depend on the publish version number, so a re-run may
    # reuse it under a new number.
    uses_publish_version = True
    settings = {{"comment": ""}}

    def extract(self, output_dir, context):
        # Write into output_dir only, and return what was written. context.name is the
        # work name, context.publish_version the number being written.
        if context.dcc is None:
            raise PluginSkipped("No scene is open.")
        scene = context.dcc.get_scene_file()
        path = Path(output_dir) / ("%s_v%03d.txt" % (context.name, context.publish_version or 0))
        path.write_text("Published from %s\\n%s\\n" % (scene, context.settings.get("comment", "")))
        return [self.element(path)]
'''

_INGESTOR = '''from tik_manager5.plugins import Ingestor, InputStamp


class {cls}(Ingestor):
    """{summary}"""

    name = "{name}"
    label = {label_literal}
    dcc = "{dcc}"
    version = "1"
    # The element roles and file extensions it can bring in.
    roles = ("{name}",)
    extensions = (".txt",)
    # "import" and/or "reference".
    modes = ("import",)

    def ingest(self, request, context):
        # request.path is the element's file, request.mode "import" or "reference",
        # request.namespace the namespace the artist chose.
        text = Path(request.path).read_text()
        print("Bringing in %d characters from %s" % (len(text), request.path))
        # Return the stamp the engine records, so the hub knows what this scene uses.
        return InputStamp(request.publish_version_id, request.number)
'''

_HOOK = '''from tik_manager5.plugins import Hook


class {cls}(Hook):
    """{summary}"""

    name = "{name}"
    label = {label_literal}
    # "*": every DCC, the hub and headless publishes; or one DCC.
    dcc = "{dcc}"
    version = "1"
    # The records it hears about: "work_version" (saves), "publish_version" (publishes).
    records = ("publish_version",)
    # The actions it hears about ("" or empty: all): "save", "increment", "publish"...
    actions = ()
    # For a publish: run before the extractors ("before_extract") or after them
    # ("after_extract", when the files exist and can still be refused).
    stage = "before_extract"

    def pre(self, event):
        # Before a number is claimed. self.veto("why") stops the save or publish; the
        # artist reads "<label> stopped the publish: why" in the DCC, the hub and
        # headless runs alike. event.info has the work, category and number;
        # event.context (publishes) the scene and the files written so far.
        if Path(str(event.info.get("work", ""))).name.startswith("tmp"):
            self.veto("works named tmp* are never published")

    def post(self, event):
        # After the record exists: event.record. A failure here is logged and shown,
        # and never undoes the record. Return a line to show the artist.
        number = event.record.body.get("number", 0)
        return "%s: saw %s v%03d." % (self.label, event.record_kind, number)
'''

_BODIES = {
    "validator": (_VALIDATOR, "Checks the scene before it is published."),
    "extractor": (_EXTRACTOR, "Writes one file of the publish version."),
    "ingestor": (_INGESTOR, "Brings a published element into the open scene."),
    "hook": (_HOOK, "Runs before and after a save or publish."),
}

_EXT = {
    "maya": ".ma",
    "houdini": ".hip",
    "nuke": ".nk",
    "blender": ".blend",
    "3dsmax": ".max",
    "*": "",
}


#: Names the templates import: a plugin class with one of these names would shadow it.
_RESERVED_CLASS_NAMES = frozenset(
    (
        "Path",
        "Validator",
        "ValidationResult",
        "Extractor",
        "PluginSkipped",
        "Ingestor",
        "InputStamp",
        "Hook",
    )
)


def _class_name(name: str) -> str:
    return "".join(part.capitalize() for part in name.split("_") if part)


def render(kind: str, name: str, dcc: str = "*", label: str = "") -> str:
    """The source of a new ``kind`` plugin called ``name`` for ``dcc``."""
    if kind not in _BODIES:
        raise TemplateError(f"say one of {', '.join(TEMPLATE_KINDS)}, not {kind!r}")
    if not _NAME.match(name or "") or keyword.iskeyword(name):
        raise TemplateError(
            f"{name!r} is not a plugin name: use lower case letters, digits and _, "
            "starting with a letter"
        )
    cls = _class_name(name)
    if keyword.iskeyword(cls) or cls in _RESERVED_CLASS_NAMES:
        raise TemplateError(
            f"{name!r} is not a plugin name: its class {cls} is a Python keyword or a name "
            "the template uses; pick another"
        )
    dcc = (dcc or "*").lower()
    body, summary = _BODIES[kind]
    label = label or name.replace("_", " ").capitalize()
    values = {
        "kind": kind,
        "name": name,
        "cls": cls,
        # Any text the artist types: a Python literal in the code, escaped in the docstring.
        "label_literal": json.dumps(label, ensure_ascii=False),
        "doc_label": label.replace("\\", "\\\\").replace('"', '\\"'),
        "dcc": dcc,
        "summary": summary,
        "dcc_flag": "" if dcc == "*" else f" --dcc {dcc}",
        "dcc_where": "" if dcc == "*" else f" in {dcc}",
        "ext": _EXT.get(dcc, ""),
    }
    return _HEADER.format(**values) + body.format(**values)


def plugin_folder_for(scope: str, project_root: Path | str | None = None) -> Path:
    """The plugin folder of ``scope`` on this machine."""
    from tik_manager5.engine.settings import UserSettings, studio_folder, user_settings_path

    if scope == "project":
        if not project_root:
            raise TemplateError("the project scope needs a project: pass --project ROOT")
        return Path(project_root) / ".tik" / "plugins"
    if scope == "studio":
        studio = studio_folder(UserSettings.load(user_settings_path()))
        if not studio:
            raise TemplateError(
                "no studio folder is set: set it in the hub's Settings or TIK_STUDIO, or "
                "pick --scope project or user"
            )
        return Path(studio) / "plugins"
    if scope == "user":
        return user_settings_path().parent / "plugins"
    raise TemplateError(f"the scope is studio, project or user, not {scope!r}")


def new_plugin(
    kind: str,
    name: str,
    dcc: str = "*",
    *,
    scope: str = "user",
    project_root: Path | str | None = None,
    folder: Path | str | None = None,
    label: str = "",
    force: bool = False,
) -> Path:
    """Write a new plugin from its template; returns the file. ``folder`` replaces the
    scope's plugin folder. Never overwrites a file unless ``force``."""
    source = render(kind, name, dcc, label)
    base = Path(folder) if folder else plugin_folder_for(scope, project_root)
    dcc = (dcc or "*").lower()
    target = (base / dcc if dcc != "*" else base) / f"{name}.py"
    if target.exists() and not force:
        raise TemplateError(f"{target} exists; pick another name or pass --force")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding="utf-8")
    return target
