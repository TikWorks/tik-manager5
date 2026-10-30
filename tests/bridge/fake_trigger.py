"""A stand-in for Trigger3's ``tik.trigger``: the version control host and its session
(guides, build, document), the provider and action registries, publish sets and bundles,
and ``maya.cmds`` for the rig build, enough for the Trigger3 handler, plugins, provider
and Tik Publish action. A session file is JSON of its guides."""

from __future__ import annotations

import json
import os
import sys
import types
from pathlib import Path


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
        self.is_modified = False

    def refresh(self):
        self.refreshed += 1


class Artifact:
    def __init__(self, kind, path):
        self.kind, self.path = kind, Path(path)


class PublishSet:
    def __init__(self, session_file, guides=None, artifacts=()):
        self.session_file = Path(session_file)
        self.guides = guides
        self.artifacts = list(artifacts)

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


class Context:
    def __init__(self, label, version, is_latest, detail):
        self.label, self.version, self.is_latest, self.detail = label, version, is_latest, detail


class VersionControl:
    pass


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
    vcs.kinds = types.SimpleNamespace(SESSION="session", GUIDES="guides")
    provider = types.ModuleType("tik.trigger.vcs.provider")
    provider.Context, provider.VersionControl = Context, VersionControl
    snapshot = types.ModuleType("tik.trigger.guides.snapshot")
    snapshot.snapshot = lambda: vcs.host.session.guides.drawn
    core = types.ModuleType("tik.trigger.core")
    core.register_action = register_action
    exceptions = types.ModuleType("tik.trigger.core.exceptions")
    exceptions.ActionExecutionError = ActionExecutionError
    publish_set = types.ModuleType("tik.trigger.core.publish_set")
    publish_set.PublishSet, publish_set.write_bundle = PublishSet, write_bundle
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
        "tik.trigger.core.publish_set": publish_set,
        "tik.trigger.actions": types.ModuleType("tik.trigger.actions"),
        "tik.trigger.actions.publish": types.ModuleType("tik.trigger.actions.publish"),
        "tik.trigger.actions.publish.publish": publish,
        "maya": maya,
        "maya.cmds": maya.cmds,
    }
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    return types.SimpleNamespace(
        host=host, providers=providers, actions=actions, cmds=maya.cmds, os=os
    )
