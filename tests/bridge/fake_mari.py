"""A stand-in for Mari's ``mari`` module: projects with metadata, backups (and the
Summary files beside them), archives, geometry with versions and channels, the Image
Manager, texture export, canvases, actions and menus, enough for the Mari handler,
plugins and menu."""

from __future__ import annotations

import json
import os
import types
import uuid as uuid_module
from pathlib import Path


class Version:
    def __init__(self, name, paths):
        self.name = name
        self.paths = list(paths)

    def meshPaths(self):  # noqa: N802
        return list(self.paths)


class Channel:
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name

    def channelNode(self):  # noqa: N802
        return self


class Geo:
    def __init__(self, name, path, channels=("Base Color", "Roughness")):
        self._name = name
        self.versions = [Version(os.path.splitext(os.path.basename(path))[0], [path])]
        self.current = self.versions[0]
        self.channels = [Channel(c) for c in channels]

    def name(self):
        return self._name

    def channelList(self):  # noqa: N802
        return list(self.channels)

    def versionNames(self):  # noqa: N802
        return [v.name for v in self.versions]

    def addVersion(self, paths, name, options=None):  # noqa: N802
        self.versions.append(Version(name, paths))

    def setCurrentVersion(self, name):  # noqa: N802
        self.current = next(v for v in self.versions if v.name == name)

    def currentVersion(self):  # noqa: N802
        return self.current


class Project:
    def __init__(self, app, name, uid=None):
        self.app = app
        self._name = name
        self._uuid = uid or str(uuid_module.uuid4())
        self.meta = {}
        self.modified = True
        self.backup_path = "/cache/" + name
        self.geos = []
        self.saves = []

    def name(self):
        return self._name

    def uuid(self):
        return self._uuid

    def isModified(self):  # noqa: N802
        return self.modified

    def backupPath(self):  # noqa: N802
        return self.backup_path

    def setBackupPath(self, path):  # noqa: N802
        self.backup_path = path

    def hasMetadata(self, name):  # noqa: N802
        return name in self.meta

    def metadata(self, name):
        return self.meta[name]

    def setMetadata(self, name, value):  # noqa: N802
        self.meta[name] = value
        self.modified = True

    def removeMetadata(self, name):  # noqa: N802
        del self.meta[name]

    def save(self, ForceSave=False, BackupOptions=None):  # noqa: N803
        self.saves.append(BackupOptions)
        self.modified = False
        if BackupOptions is None:
            return
        suffix = BackupOptions["Suffix"]
        if "readonly" in self.backup_path:
            raise RuntimeError("cannot write to " + self.backup_path)
        folder = Path(self.backup_path)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"Project{suffix}.mri").write_text(json.dumps(self.state()))
        (folder / f"Summary{suffix}.txt").write_text(f"[General]\nUuid={self._uuid}\n")

    def state(self):
        return {
            "name": self._name,
            "uuid": self._uuid,
            "meta": self.meta,
            "geos": [[g.name(), g.current.paths[0]] for g in self.geos],
        }

    def close(self, ConfirmIfModified=True):  # noqa: N803
        self.app.closes.append(ConfirmIfModified)
        self.app.current = None


class App:
    def __init__(self, version="7.0v2"):
        self._version = version
        self.current = None
        self.known = {}
        self.images = []
        self.exports = []
        self.closes = []
        self.actions = []
        self.menus = []
        self.connections = []
        self.messages = []
        self.log = []
        self.hud = True


def make_mari(version="7.0v2"):
    app = App(version)
    module = types.ModuleType("mari")
    module.state = app

    major, minor = version.split("v")[0].split(".")
    module.app = types.SimpleNamespace(
        version=lambda: types.SimpleNamespace(
            major=lambda: int(major), string=lambda: version.split("v")[0]
        ),
        activateMainWindow=lambda: None,
        log=app.log.append,
    )

    def current():
        return app.current

    def project_list():
        return list(app.known.values())

    def generate_suffix():
        return "-2026-10-15_10-00-00"

    def restore_backup(path, uid=None):
        data = json.loads(Path(path).read_text())
        if uid is None:
            uid = str(uuid_module.uuid4())  # a copy: a new project
        project = Project(app, data["name"], uid)
        project.meta = dict(data["meta"])
        project.geos = [Geo(n, p) for n, p in data["geos"]]
        project.modified = False
        app.known[uid] = project
        return types.SimpleNamespace(uuid=lambda: uid)

    def extract(path):
        data = json.loads(Path(path).read_text())
        return restore_backup_data(data)

    def restore_backup_data(data):
        uid = data["uuid"]
        project = Project(app, data["name"], uid)
        project.meta = dict(data["meta"])
        project.geos = [Geo(n, p) for n, p in data["geos"]]
        app.known[uid] = project
        return types.SimpleNamespace(uuid=lambda: uid)

    def open_project(uid):
        app.current = app.known[uid]

    def archive(uid, path):
        if app.current is not None:
            raise RuntimeError("archive needs the project closed")
        Path(path).write_text(json.dumps(app.known[uid].state()))

    def create(name, geo_path, channels, _shaders, meta):
        project = Project(app, name)
        project.geos = [Geo(name, geo_path, [c.name for c in channels])]
        project.created_meta = meta
        app.known[project.uuid()] = project
        app.current = project

    module.projects = types.SimpleNamespace(
        current=current,
        list=project_list,
        generateRestoreSuffix=generate_suffix,
        restoreBackup=restore_backup,
        extract=extract,
        open=open_project,
        archive=archive,
        create=create,
        opened="opened",
        saved="saved",
        closed="closed",
    )

    class ChannelInfo:
        def __init__(self, name, width, height, depth, ColorspaceSettings=None):  # noqa: N803
            self.name = name
            self.scalar = ColorspaceSettings is not None and ColorspaceSettings.scalar

    class ColorspaceConfig:
        scalar = False

        def setScalar(self, value):  # noqa: N802
            self.scalar = value

    module.ChannelInfo = ChannelInfo
    module.ColorspaceConfig = ColorspaceConfig
    module.Image = types.SimpleNamespace(DEPTH_HALF=16)

    def geo_list():
        return list(app.current.geos) if app.current else []

    def geo_load(path, options=None):
        if not os.path.exists(path):
            return []
        geo = Geo(os.path.splitext(os.path.basename(path))[0], path)
        app.current.geos.append(geo)
        return [geo]

    def geo_remove(geo):
        app.current.geos.remove(geo)

    module.geo = types.SimpleNamespace(
        list=geo_list,
        load=geo_load,
        remove=geo_remove,
        setCurrent=lambda geo: setattr(app, "selected", geo),
    )
    module.images = types.SimpleNamespace(load=lambda path: app.images.append(path) or [path])

    class ExportItem:
        def setSourceNode(self, node):  # noqa: N802
            self.node = node

        def setFileTemplate(self, template):  # noqa: N802
            self.template = template

    def add_export_item(item, geo):
        item.geo = geo

    def export_textures(items, folder, ShowProgressDialog=True):  # noqa: N803
        app.exports.append((items, folder))
        for item in items:
            for udim in (1001, 1002):
                rel = (
                    item.template.replace("$ENTITY", item.geo.name())
                    .replace("$CHANNEL", item.node.name())
                    .replace("$UDIM", str(udim))
                )
                path = Path(folder) / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("tile")

    module.ExportItem = ExportItem
    module.exports = types.SimpleNamespace(
        addExportItem=add_export_item, exportTextures=export_textures
    )

    class Captured:
        def __init__(self, w, h):
            self.size = (w, h)

        def save(self, path):
            Path(path).write_bytes(b"canvas %dx%d" % self.size)
            return True

    class Canvas:
        def getDisplayProperty(self, name):  # noqa: N802
            return app.hud

        def setDisplayProperty(self, name, value):  # noqa: N802
            app.hud = value

        def capture(self, w, h):
            assert not app.hud, "the HUD is hidden while capturing"
            return Captured(w, h)

    module.canvases = types.SimpleNamespace(
        current=lambda: Canvas(),
        paintBuffer=lambda: types.SimpleNamespace(bake=lambda: app.log.append("baked")),
    )

    def create_action(name, script):
        action = types.SimpleNamespace(name=name, script=script)
        app.actions.append(action)
        return action

    module.actions = types.SimpleNamespace(create=create_action)
    module.menus = types.SimpleNamespace(
        addAction=lambda action, path: app.menus.append((path, action.name))
    )
    module.utils = types.SimpleNamespace(
        connect=lambda signal, slot: app.connections.append((signal, slot)),
        message=lambda text, title="": app.messages.append(text),
    )
    return module
