"""A stand-in for Trigger3's ``tik.trigger``: the version control host and its session
(guides, build, document), the provider and action registries, references, publish sets
and bundles, the Tik Publish data step, and ``maya.cmds`` for the rig build, enough for
the Trigger3 handler, plugins, provider and Tik Publish action. A session file is JSON of
its guides; a document is a dict of field values."""

from __future__ import annotations

import json
import os
import re
import sys
import types
from pathlib import Path
from urllib.parse import parse_qsl, quote, unquote, urlencode

LIVE, PROMOTED, PINNED, WORK = "live", "promoted", "pinned", "work"
_REFERENCE = re.compile(r"^([a-z][a-z0-9_]+):(?![/\\])(.*)$")


def is_reference(value):
    return isinstance(value, str) and bool(_REFERENCE.match(value))


class ItemRef:
    def __init__(self, scheme, item, query=None):
        self.scheme, self.item, self.query = scheme, item, dict(query or {})

    def _number(self, key):
        value = self.query.get(key)
        return int(value) if value not in (None, "") else None

    @property
    def via(self):
        return self.query.get("via", "")

    @property
    def version(self):
        return self._number("v")

    @property
    def work_version(self):
        return self._number("wv")

    @property
    def role(self):
        return self.query.get("role", "")

    @property
    def policy(self):
        if self.work_version is not None:
            return WORK
        if self.version is not None:
            return PINNED
        return self.via if self.via in (LIVE, PROMOTED) else ""

    def text(self):
        query = "?" + urlencode(self.query) if self.query else ""
        return "{}:{}{}".format(self.scheme, quote(self.item, safe=""), query)


def parse(value):
    scheme, rest = _REFERENCE.match(value).groups()
    item, _sep, query = rest.partition("?")
    return ItemRef(scheme, unquote(item), dict(parse_qsl(query)))


class Resolved:
    def __init__(self, path, note=""):
        self.path, self.note = Path(path), note


class ItemInfo:
    def __init__(
        self,
        label,
        kind="",
        policy="",
        number=None,
        newest=None,
        read_only=True,
        ref="",
        location="",
    ):
        self.label, self.kind, self.policy = label, kind, policy
        self.number, self.newest, self.read_only, self.ref = number, newest, read_only, ref
        self.location = location

    def log_line(self):
        return f"{self.label} {self.policy} v{self.number or 0:03d}"


class Guides:
    def __init__(self, session):
        self.session = session
        self.modules = []
        self.drawn = False

    def draw(self, poses="keep"):
        self.drawn = True

    def clear_rendering(self):
        self.drawn = False

    def export(self, path):
        Path(path).write_text(json.dumps({"guides": self.modules, "drawn": self.drawn}))

    def import_(self, path):
        self.modules.extend(json.loads(Path(path).read_text())["guides"])


class TriggerSession:
    def __init__(self, file_path=None):
        self.file_path = Path(file_path) if file_path else None
        self.guides = Guides(self)
        self.document = {"doc": True}
        self.built = 0
        self.touched = 0

    def touch(self):
        self.touched += 1

    def build(self):
        self.built += 1
        self.guides.drawn = False  # a build deletes the guide joints


class Feedback:
    def __init__(self):
        self.errors = []

    def pop_error(self, title, text, detail=""):
        self.errors.append(text)


class Host:
    def __init__(self):
        self.session = TriggerSession()
        self.is_modified = False
        self.refreshed = 0
        self.feedback = Feedback()

    @property
    def session_path(self):
        path = self.session.file_path if self.session is not None else None
        return str(path) if path else ""

    def save_as(self, path):
        Path(path).write_text(json.dumps({"guides": self.session.guides.modules}))
        self.session.file_path = Path(path)
        self.is_modified = False
        return Path(path)

    def open(self, path):
        data = json.loads(Path(path).read_text())
        self.session = TriggerSession(path)
        self.session.guides.modules = list(data["guides"])
        self.session.document = dict(data.get("document") or {"doc": True})
        self.is_modified = False

    def refresh(self):
        self.refreshed += 1


class Artifact:
    def __init__(self, kind, path):
        self.kind, self.path = kind, Path(path)


class PublishSet:
    def __init__(self, session_file, guides=None, artifacts=(), document=None):
        self.session_file = Path(session_file)
        self.guides = guides
        self.artifacts = list(artifacts)
        self.document = dict(document or {})
        self.inputs = []

    @classmethod
    def collect(cls, session_file, document, guides=None):
        return cls(session_file, guides, [Artifact("guides", guides)] if guides else [])


def write_bundle(publish_set, target, store_root):
    target = Path(target)
    target.mkdir(parents=True)
    store_root.mkdir(parents=True, exist_ok=True)
    (store_root / "shared.bin").write_text("dependency")
    session = publish_set.session_file
    (target / session.name).write_text(session.read_text())
    if publish_set.guides:
        (target / (session.stem + ".trg")).write_text(Path(publish_set.guides).read_text())
    if publish_set.inputs:
        (target / "manifest.json").write_text(json.dumps({"inputs": publish_set.inputs}))


PUBLISHED_INPUTS = "published_inputs"


def write_session(publish_set, target, store_root):
    """Trigger's: the published .tr alone, its inputs in its meta."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    store_root.mkdir(parents=True, exist_ok=True)
    (store_root / "shared.bin").write_text("dependency")
    data = json.loads(publish_set.session_file.read_text() or "{}")
    if publish_set.inputs:
        data.setdefault("meta", {})[PUBLISHED_INPUTS] = list(publish_set.inputs)
    target.write_text(json.dumps(data))
    return target


def write_extras(publish_set, target, session_name, store_root):
    """Trigger's: the guides, the Shape Joints files and the manifest; their pieces."""
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    pieces = {}
    for artifact in publish_set.artifacts:
        if artifact.kind == "guides":
            name = artifact.path.name
            (target / name).write_text(Path(artifact.path).read_text())
            pieces["guides"] = name
        elif artifact.kind == "shape_joints":
            name = artifact.path.name
            (target / name).write_text(Path(artifact.path).read_text())
            mesh = name.rsplit("_joints.", 1)[0]  # .usdc, or .usda from before
            pieces["shape_joints_" + mesh] = name
    manifest = {"session": session_name, "inputs": list(publish_set.inputs)}
    (target / "manifest.json").write_text(json.dumps(manifest))
    pieces["manifest"] = "manifest.json"
    return pieces


def pin_to_inputs(document, inputs):
    """Trigger's: point every reference at the input naming the same item."""
    pinned = {}
    for value in inputs:
        ref = parse(value)
        pinned[(ref.scheme, ref.item)] = value
    changed = 0
    for field, value in list(document.items()):
        if is_reference(value):
            ref = parse(value)
            found = pinned.get((ref.scheme, ref.item))
            if found and found != value:
                document[field] = found
                changed += 1
    return changed


def publish_dependencies(publish_set, provider, notes="", log=None):
    """Trigger's data step over a dict document: check all, publish the work versions,
    pin every reference of the copy, fill ``inputs``."""
    values = [v for v in publish_set.document.values() if is_reference(v)]
    problems = [p for p in (provider.check(parse(v)) for v in values) if p]
    pins = {}
    for value in values:
        if parse(value).policy not in (WORK, PINNED):
            pins[value] = pins.get(value) or provider.pinned(parse(value))
            if not pins[value]:
                problems.append(f"{value}: cannot say which version it resolves to")
    if problems:
        raise ActionExecutionError("nothing was published:\n" + "\n".join(problems))
    published = {}
    for field, value in list(publish_set.document.items()):
        if is_reference(value) and parse(value).policy == WORK:
            published[value] = published.get(value) or provider.publish_data(parse(value), notes)
            publish_set.document[field] = published[value]
            if log:
                log(f"{field}: published {value} as {published[value]}")
        elif value in pins:
            publish_set.document[field] = pins[value]
    inputs = []
    for value in publish_set.document.values():
        if is_reference(value) and value not in inputs:
            inputs.append(value)
    publish_set.inputs = inputs
    return published


class Context:
    def __init__(self, label, version, is_latest, detail):
        self.label, self.version, self.is_latest, self.detail = label, version, is_latest, detail


class Managed:
    def __init__(self, kind, ref="", label="", frozen=False, status="", published=False):
        self.published = published
        self.kind, self.ref, self.label, self.frozen = kind, ref, label, frozen
        self.status = status

    @property
    def is_item(self):
        return self.kind in ("work", "publish")


def kind_for(extensions, declared=""):
    if declared:
        return declared
    wanted = {e if e.startswith(".") else "." + e for e in extensions}
    known = {
        ".trw": "weights",
        ".json": "face_scheme",
        ".usdc": "shape_author",
        ".usda": "shape_author",
        ".tr": "session",
    }
    return next((known[e] for e in wanted if e in known), "file")


class VersionControl:
    name = ""

    def pinned(self, ref):
        info = self.describe(ref)
        query = {k: v for k, v in ref.query.items() if k not in ("via", "wv")}
        query["v"] = str(info.number)
        return ItemRef(ref.scheme, ref.item, query).text()

    def display_label(self):
        return self.label


class ActionExecutionError(RuntimeError):
    pass


class PublishAction:
    notes = ""

    def validate(self, ctx):
        return []


class Cmds:
    def __init__(self):
        self.scene = "/maya/scene.ma"
        self.type = "mayaAscii"
        self.modified = True
        self.saved = []
        self.exported = []

    def file(
        self,
        path=None,
        query=False,
        sceneName=False,  # noqa: N803
        rename=None,
        save=False,
        type=None,  # noqa: A002
        force=False,
        modified=None,
        exportAll=False,  # noqa: N803
        preserveReferences=False,  # noqa: N803
    ):
        if query:
            if modified:
                return self.modified
            if type:
                return [self.type]
            return self.scene
        if modified is not None:
            self.modified = modified
        if exportAll:
            Path(path).write_text("maya binary")
            self.exported.append((path, type))
            return path
        if rename is not None:
            if not rename:
                raise RuntimeError("Maya cannot rename the scene to nothing")
            self.scene = rename
        if save:
            Path(self.scene).write_text("maya binary")
            self.saved.append((self.scene, type))
            self.modified = False
        if type:
            self.type = type


class FileStatus:
    def __init__(self, text="", state="", detail=""):
        self.text, self.state, self.detail = text, state, detail


def file_status(provider, path, kind=""):
    """Trigger's ``vcs.file_status`` (tik/trigger/vcs/__init__.py), on ``provider``: the
    same lines, so a test reads what the tools show."""
    if provider is None:
        return FileStatus()
    label = provider.display_label()
    context = provider.context(str(path)) if path else None
    found = provider.manages(str(path).replace("\\", "/"), kind) if path else None
    if context is not None:
        text = context.label
        if context.version is not None:
            text = f"{text} · v{context.version:03d}"
        if found is not None and (found.frozen or found.published):
            text = f"{text} · published"
        return FileStatus(text, "latest" if context.is_latest else "older", context.detail)
    if found is not None and found.kind == "publish":
        number = parse(found.ref).version if found.ref else None
        said = f" v{number:03d}" if number is not None else ""
        return FileStatus(
            f"{found.label or label} · publish{said} · read-only", "publish", found.status
        )
    return FileStatus(f"Not a {label} work", "none")


def install(monkeypatch, version="3.1.0"):
    host = Host()
    providers, actions = {}, {}

    def register_provider(name):
        def add(cls):
            providers[name] = cls
            return cls

        return add

    def register_action(name, **options):
        def add(cls):
            actions[name] = (cls, options)
            return cls

        return add

    tik = types.ModuleType("tik")
    trigger = types.ModuleType("tik.trigger")
    trigger.VERSION = version
    vcs = types.ModuleType("tik.trigger.vcs")
    vcs.host = host
    vcs.register_provider = register_provider
    vcs.active = lambda: None  # a test sets the provider in use
    vcs.file_status = lambda path, kind="": file_status(vcs.active(), path, kind)
    vcs.kinds = types.SimpleNamespace(
        SESSION="session",
        GUIDES="guides",
        FACE_SCHEME="face_scheme",
        SHAPE_AUTHOR="shape_author",
        EXTENSIONS={
            "weights": (".trw",),
            "animation": (".tra",),
            "face_scheme": (".json",),
            "shape_author": (".usdc", ".usda"),
        },
        kind_for=kind_for,
    )
    provider = types.ModuleType("tik.trigger.vcs.provider")
    provider.Context, provider.VersionControl = Context, VersionControl
    provider.ItemInfo, provider.Managed = ItemInfo, Managed
    provider.WORK, provider.PUBLISH, provider.PROJECT = "work", "publish", "project"
    references = types.ModuleType("tik.trigger.core.references")
    references.ItemRef, references.Resolved = ItemRef, Resolved
    references.is_reference, references.parse = is_reference, parse
    references.LIVE, references.PROMOTED = LIVE, PROMOTED
    references.PINNED, references.WORK = PINNED, WORK
    snapshot = types.ModuleType("tik.trigger.guides.snapshot")
    snapshot.snapshot = lambda: vcs.host.session.guides.drawn
    core = types.ModuleType("tik.trigger.core")
    core.register_action = register_action
    core.references = references
    exceptions = types.ModuleType("tik.trigger.core.exceptions")
    exceptions.ActionExecutionError = ActionExecutionError
    publish_set = types.ModuleType("tik.trigger.core.publish_set")
    publish_set.PublishSet, publish_set.write_bundle = PublishSet, write_bundle
    publish_set.write_session, publish_set.write_extras = write_session, write_extras
    publish_set.PUBLISHED_INPUTS = PUBLISHED_INPUTS
    publish_set.pin_to_inputs = pin_to_inputs
    data = types.ModuleType("tik.trigger.actions.publish.data")
    data.publish_dependencies = publish_dependencies
    publish = types.ModuleType("tik.trigger.actions.publish.publish")
    publish.PublishAction = PublishAction
    maya = types.ModuleType("maya")
    maya.cmds = Cmds()
    tik.trigger, trigger.vcs = trigger, vcs
    modules = {
        "tik": tik,
        "tik.trigger": trigger,
        "tik.trigger.vcs": vcs,
        "tik.trigger.vcs.provider": provider,
        "tik.trigger.guides": types.ModuleType("tik.trigger.guides"),
        "tik.trigger.guides.snapshot": snapshot,
        "tik.trigger.core": core,
        "tik.trigger.core.exceptions": exceptions,
        "tik.trigger.core.references": references,
        "tik.trigger.core.publish_set": publish_set,
        "tik.trigger.actions": types.ModuleType("tik.trigger.actions"),
        "tik.trigger.actions.publish": types.ModuleType("tik.trigger.actions.publish"),
        "tik.trigger.actions.publish.publish": publish,
        "tik.trigger.actions.publish.data": data,
        "maya": maya,
        "maya.cmds": maya.cmds,
    }
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    return types.SimpleNamespace(
        host=host, providers=providers, actions=actions, cmds=maya.cmds, os=os
    )
