# Writing plugins

Tik Manager's publish is made of plugins: **validators** check the scene, **extractors**
write the files of a publish version, **ingestors** bring a published element into a
scene, and **hooks** run before and after a save or a publish. This page is for the TD who
writes them. If you have never written one, do [your first check](first_plugin.md) first; it
is one short file.

```{tik-diagram} publish-steps
```

Each kind has a worked example below that you can copy as it is. Runnable examples of all
five kinds, which the test suite runs, are in
[`docs/examples/plugins`](https://github.com/TikWorks/tik-manager5/tree/main/docs/examples/plugins).

Plugins are Python files. They run inside the DCC (Maya 2023 runs Python 3.9), so write
Python 3.9: no `match`, no `X | Y` types outside annotations.

## The kit

```
tik plugins new validator uv_sets --dcc maya --scope studio   # a commented template
tik plugins test uv_sets shot010.ma                           # run it on a scene, headless
tik plugins test uv_sets shot010.ma --fix                     # and its fix
tik plugins list                                              # every plugin and what broke
```

- `tik plugins new KIND [NAME] [--dcc DCC] [--scope studio|project|user]` writes a
  template that works as it is, with a comment on every line you may change. `--scope
  project` needs `--project ROOT`; `--folder DIR` writes anywhere.
- `tik plugins test PLUGIN SCENE` opens the scene in the DCC's batch interpreter
  (`mayapy`, `hython`, `Nuke -t`, `blender -b`; the DCC comes from the scene's extension
  or `--dcc`; `--python` or `TIK_MAYA_BATCH` name the interpreter) and runs the one plugin
  the way a publish would: with the studio's, the project's and the category's settings.
  It prints a validator's result (and after `--fix`), the files an extractor wrote
  (`--output DIR` keeps them), a hook's veto, or what an ingestor did with the file
  (`SCENE` is then the file to bring in, `--role` its role). Exit 0 means it passed.
- `tik plugins list [--dcc maya] [--kind hook] [--json]` lists every plugin once per scope,
  with its version, the DCCs it runs in, and which later scope replaces it, then the files
  that did not load and why. A file that imports `maya.cmds` loads only inside Maya and is
  listed apart. The hub shows the same under **Project > Plugins...**, with each
  traceback, and its **New Plugin...** button writes a template.

## Where plugins live

A publish loads, in order (a later scope replaces an earlier plugin of the same kind, DCC
and name):

| scope | folder |
|---|---|
| Tik Manager (`builtin`) | `bridge/tik_bridge/plugins/<dcc>/` |
| installed package (`package`) | the `tik_manager5.plugins` entry point group |
| `studio` | `<studio folder>/plugins/` (TM4's commons folder) |
| `project` | `<project>/.tik/plugins/` |
| `user` | `plugins/` beside your settings file, then each `TIK_PLUGIN_PATH` folder |

A plugin for one DCC goes in the folder's `<dcc>/` sub-folder (`plugins/maya/uv_sets.py`);
a plugin for any DCC goes in the folder itself. Files whose name starts with `_` are
skipped. TM4 plugins in `<dcc>/validation`, `<dcc>/extract` and `<dcc>/ingest` load
unchanged.

A category lists the validators and extractors its publish runs (Settings > Project >
Categories); with no list, a publish runs every one loaded. Each publish version records
every plugin that ran with its version and the sha256 of its file, so bump `version`
whenever behaviour changes.

## Settings

Declare settings as a dict on the class. A plain value is its default; a `Setting` adds a
label, choices and help, and `from_metadata` takes the value from the project's metadata.
Studios, projects and categories override them in Settings; the plugin reads the merged
values in `context.settings`.

```python
from tik_manager5.plugins import Setting

settings = {
    "max_items": 100,
    "mode": Setting("strict", choices=("strict", "lenient"), help="How hard to look."),
    "fps": Setting(24.0, from_metadata="fps"),
}
```

## A validator

Checks the scene (`target = "scene"`) or the files the extractors wrote (`target =
"package"`). Return `ValidationResult.ok()`, `.warning()` or `.failed()`; `items` lists what
is wrong and drives the Select button. `fix` and `select` are optional and add the Fix and
Select buttons. `ignorable = True` lets the artist publish anyway, with a recorded reason.
`fast = True` also runs it after every save, as a "3 issues" badge on the work version in
the hub (keep it under a second).

```python
"""Every mesh has exactly one UV set."""

from tik_manager5.plugins import ValidationResult, Validator


class UvSets(Validator):
    name = "uv_sets"
    label = "UV sets"
    dcc = "maya"
    version = "1"
    fast = True
    settings = {"allowed": 1}

    def check(self, context):
        from maya import cmds

        allowed = context.settings["allowed"]
        meshes = cmds.ls(type="mesh", noIntermediate=True, long=True) or []
        extra = [
            m for m in meshes if len(cmds.polyUVSet(m, query=True, allUVSets=True) or []) > allowed
        ]
        if extra:
            return ValidationResult.failed(
                "%d meshes have extra UV sets." % len(extra), items=extra
            )
        return ValidationResult.ok("Every mesh has %d UV set." % allowed)

    def fix(self, context, result):
        from maya import cmds

        for mesh in result.items:
            for uv_set in (cmds.polyUVSet(mesh, query=True, allUVSets=True) or [])[1:]:
                cmds.polyUVSet(mesh, delete=True, uvSet=uv_set)
        return self.check(context)

    def select(self, context, result):
        from maya import cmds

        cmds.select(result.items)
```

Import the DCC's module inside the methods, not at the top of the file: the hub and
`tik plugins list` then load the file outside Maya too.

## An extractor

Writes files into `output_dir` and returns them with `self.element(path)`. `role` names
what it writes (scene, alembic, fbx, usd, preview...): ingestors and the hub find elements
by role. Raise `PluginSkipped("why")` when there is nothing to write and `PluginFailure("why")`
when it cannot. `optional = True` lets the artist switch it off in the Publish window.

```python
"""The selected cameras as an FBX."""

from pathlib import Path

from tik_manager5.plugins import Extractor, PluginSkipped


class CameraFbx(Extractor):
    name = "camera_fbx"
    label = "Camera FBX"
    dcc = "maya"
    version = "1"
    role = "camera"
    extensions = (".fbx",)
    optional = True

    def extract(self, output_dir, context):
        from maya import cmds, mel

        cameras = [
            c for c in cmds.ls(type="camera") if not cmds.camera(c, query=True, startupCamera=True)
        ]
        if not cameras:
            raise PluginSkipped("The scene has no camera.")
        path = Path(output_dir) / ("%s_v%03d_camera.fbx" % (context.name, context.publish_version))
        cmds.select(cmds.listRelatives(cameras, parent=True))
        mel.eval('FBXExport -f "%s" -s' % path.as_posix())
        return [self.element(path)]
```

## An ingestor

Brings one element of a publish version into the open scene (Load in the hub, the scene
inventory's Update). `roles` and `extensions` say what it accepts, `modes` whether it can
import, reference or both. Return the `InputStamp` so Tik Manager knows what the scene uses.

```python
"""A published camera FBX, imported or referenced."""

from tik_manager5.plugins import Ingestor, InputStamp


class CameraFbxIn(Ingestor):
    name = "camera_fbx_in"
    label = "Camera FBX"
    dcc = "maya"
    version = "1"
    roles = ("camera",)
    extensions = (".fbx",)
    modes = ("import", "reference")

    def ingest(self, request, context):
        from maya import cmds

        path = request.path.as_posix()
        if request.mode == "reference":
            cmds.file(path, reference=True, namespace=request.namespace or "camera")
        else:
            cmds.file(path, i=True, namespace=request.namespace or "camera")
        return InputStamp(request.publish_version_id, request.number)
```

## A hook

Runs around saves (`records = ("work_version",)`) and publishes (`("publish_version",)`),
in every DCC, the hub and headless publishes alike. `pre` runs before a version number is
claimed and may stop it with `self.veto("why")`: the artist reads "<label> stopped the
publish: why" everywhere. For a publish, a hook is a step of the workflow (`stage =
"before_extract"` or `"after_extract"`, when the files exist and may still be refused) and
is pinned in the publish version's provenance. `post` runs after the record exists; a
failure there is logged and shown and never undoes the record. Its returned line is shown to
the artist and recorded in the record's `hooks` annotation. A hook that crashes in `pre`
stops the publish (it fails closed).

```python
"""Tells the farm about each publish, and stops publishes during a delivery freeze."""

import json
import urllib.request
from pathlib import Path

from tik_manager5.plugins import Hook

FREEZE = Path("//studio/pipeline/DELIVERY_FREEZE")


class FarmNotify(Hook):
    name = "farm_notify"
    label = "Farm"
    dcc = "*"
    version = "1"
    records = ("publish_version",)
    actions = ("publish",)
    stage = "before_extract"

    def pre(self, event):
        if FREEZE.exists():
            self.veto("deliveries are frozen until %s" % FREEZE.read_text().strip())

    def post(self, event):
        body = json.dumps({"publish_version": event.record.id, "work": event.info.get("work")})
        request = urllib.request.Request(
            "http://farm:8080/jobs", body.encode(), {"Content-Type": "application/json"}
        )
        urllib.request.urlopen(request, timeout=5)
        return "The farm has publish version v%03d." % event.record.body["number"]
```

`event` carries `record_kind`, `action` (`new_work_version` for a new work version, `save` for a save over one,
`publish`),
`phase` (`pre`, `step`, `post`), `record` (after), `info` (`work`, `category`, `number`,
`work_version_id`), `principal`, `dcc` and, for a publish step, `context` with the scene
and the elements written so far.

## An extension

A tool in the hub's Tools menu, run inside the DCC with no Qt there (TM4's extensions).
`menu` and `order` place it, `needs_work` disables it until the scene is a work version,
`needs_capabilities` hides it in a DCC that cannot do it, `confirm` asks first, and
`preview` makes the hub show what it would change before `run`. `run` returns the sentence
the artist reads. Put studio extensions in `<studio folder>/plugins/<dcc>/extension/`.

Worked examples: `docs/examples/plugins/scene_report.py` (runs in any DCC, with a
preview) and Tik Manager's own Set FPS, Set Frame Range and Apply Project Settings in
`bridge/tik_bridge/extensions.py`.

## A tool of your own

A tool outside Tik Manager (a standalone editor whose documents are files of its own
format) can keep those documents as works, the way Face Designer's schemes and Shape
Author's working files are kept, without Tik Manager naming it. The tool's package ships
a tool file, `<id>.tiktool.json`, and puts its folder on `TIK_TOOL_PATH` (separated as
`PATH` is):

```json
{"id": "drawer", "name": "Drawer", "extensions": [".drw"], "document_kind": "drawing"}
```

`id` is the works' `dcc`, `name` the one the hub shows, `extensions` the document's
formats (preferred first) and `document_kind` the kind Trigger's version control asks for
(`new_document_work`, `new_document_version`, `publish_elements`, `pick`). A tool claims
no scene extension, so a DCC never opens its files, and a tool Tik Manager ships keeps its
own entry. `tik_manager5.core.dccs.register_tool` does the same from Python.

A tool whose result comes from a long job (a training) can take its publish version
number before the job starts: `reserve_publish(ref)` claims the next number of the work
version's publish and returns a reservation (a dict to keep as JSON, its `label` the
number as an artist reads it). `publish_elements(..., reserved=reservation)` then
publishes into that number, whatever was published meanwhile; `release_publish(reservation,
reason)` gives it up, and the hub shows it as abandoned. A number is never used twice.

A tool that makes several files in one go (TikWorks' Auto Face makes a model, a Shape Author
file, a Face Designer file and a rig) asks where all of them go once, before it makes
anything: `place_slots(tool, slots, name)` opens the hub's [Save Works](../user_guide/saving.md)
window with a row for each slot (`{"key", "label", "kind"}`) and returns
`{"root", "name", "places": {key: place}}`, or `{}` when it was cancelled. It writes nothing
and never makes or chooses a category. The saving verbs then take a place and ask nothing:

- `new_scene_work(place, name, notes)` saves the open scene as a new work, and
  `publish_scene(notes)` publishes it as its category says;
- `new_document_work(kind, name, write, place=place)` and `publish_document(ref, extras, notes)`
  for a tool's document, `extras` the files published with it, by element (a folder becomes a
  bundle, its files the pieces);
- `new_work_from_file(kind, name, path, beside=folder, place=place, also=[files])` for a data
  file: `beside` is the folder kept next to it, `also` are single files kept next to it;
- `save_new_work(host, place=place, name=name)` for the Trigger session itself;
- `publish_snapshot(place, name, path, notes)` publishes one file as it is, with no work.

A name that is there already gets its next version. To ask the artist first,
`works_there(places, slots)` (each slot with the `name` its work gets) lists the slots whose
work exists: `{"key", "label", "keeps"}`, `label` its latest work version and `keeps` why that
one cannot be saved over (someone else saved it), or `""`. `over_latest(places)` returns places
with which the same verbs save over that latest work version instead, as Save does; a version
that may not change still gets the next one. A publish is a new publish version either way.

Every one of the saving verbs returns a reference, and raises `LookupError` with Tik Manager's own
sentence when it is refused, so the tool can say which file was not saved and which were.

## Approval

Plugin files in the studio and project folders run on every artist's machine. Plugin
approval (TM5-125) loads only the files whose sha256 an administrator approved, for every
kind, hooks included; `tik plugins list --json` and the Plugins view show each file's
sha256.
