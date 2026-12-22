"""Mari (TM4's ``dcc/mari/main.py``), through Mari's own Python API (``mari``).

Mari has no Save As: a project lives in Mari's own cache, and a file only exists as a
backup (``.mri``) or an archive (``.mra``). TM4 mimicked Save As with a backup into the
work folder, then guessed which ``.mri`` was the open one by picking the last
``*_tikmanager.mri`` in the folder ("is there a way to get the accurate one?"). Here:

- the backup's name comes from the work version (``Project-<work>_v003.mri``), so each
  version names its own file and never collides with another;
- the file a project was saved to is kept in the project's own metadata, so the open
  scene is always the right file, even after a restore.

Ingest goes further than TM4, which could only create a project from a mesh:

- a published mesh starts a project when none is open (TM4's channels) and is added to
  the open project otherwise;
- the scene inventory updates a mesh to a newer publish as a new **geometry version**
  of the same object, so the painting stays;
- a published image goes into the Image Manager.

The stamps live in the project metadata (``tik_inputs``), so they travel with backups
and archives.

Python 3.9 syntax: this runs inside Mari. ``mari`` is imported inside methods, so the
module imports anywhere.
"""

from __future__ import annotations

import configparser
import json
import os
import re
from typing import Any, Dict, List, Mapping, Optional

from tik_bridge.handlers.base import DccHandler

__all__ = [
    "IMAGE_EXTENSIONS",
    "MESH_EXTENSIONS",
    "NO_PROJECT",
    "Input",
    "MariHandler",
    "backup_uuid",
]

MESH_EXTENSIONS = (".obj", ".fbx", ".abc", ".usd", ".usda", ".usdc", ".usdz", ".ptx")
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".tga", ".exr", ".psd", ".tx")
NO_PROJECT = "No Mari project is open. Open or create one, or ingest a published mesh."
#: Project metadata: the file the project was last saved to, and the input stamps.
SCENE_KEY = "tik_scene"
STAMP_KEY = "tik_inputs"
#: TM4's new-project channels: (name, scalar).
CHANNELS = (("Base Color", False), ("Specular", True), ("Roughness", True), ("Bump", True))


def _mari():
    import mari

    return mari


def backup_uuid(mri_path: str) -> Optional[str]:
    """The project uuid of a backup, from the ``Summary-*.txt`` Mari writes beside it."""
    stem = os.path.splitext(os.path.basename(mri_path))[0]
    summary = os.path.join(
        os.path.dirname(mri_path), stem.replace("Project", "Summary", 1) + ".txt"
    )
    config = configparser.ConfigParser()
    try:
        config.read(summary, encoding="utf-8")
        return config["General"]["Uuid"] or None
    except (KeyError, configparser.Error):
        return None


class Input:
    """What an ingest brought in: a geometry (``geo``) or an Image Manager ``image``."""

    def __init__(self, key: str, kind: str, name: str, path: str = ""):
        self.key = key
        self.kind = kind
        self.name = name
        self.path = path

    def __eq__(self, other) -> bool:
        return isinstance(other, Input) and other.key == self.key

    def __hash__(self) -> int:
        return hash(self.key)

    def __str__(self) -> str:
        return self.name

    def __repr__(self) -> str:
        return "<Input %s>" % self.key


class MariHandler(DccHandler):
    """The open Mari project."""

    name = "mari"
    formats = [".mri"]
    #: What it does (TM5-155; tests/bridge/test_capabilities.py keeps it true).
    CAPABILITIES = frozenset({"thumbnail", "ingest"})
    thumbnails_enabled = True

    # -- identity and the project ---------------------------------------------------------

    def get_dcc_version(self) -> str:
        version = _mari().app.version()
        text = getattr(version, "string", None)
        return str(text()) if callable(text) else str(version.major())

    def project(self):
        return _mari().projects.current()

    def _require(self):
        project = self.project()
        if project is None:
            raise RuntimeError(NO_PROJECT)
        return project

    def current_scene(self) -> Optional[str]:
        project = self.project()
        if project is None or not project.hasMetadata(SCENE_KEY):
            return None
        path = str(project.metadata(SCENE_KEY) or "")
        return os.path.normpath(path) if path else None

    def is_modified(self) -> bool:
        project = self.project()
        return bool(project is not None and project.isModified())

    def _backup(self, abs_path: str, remember: bool) -> str:
        """Back the project up into ``abs_path``'s folder, named after it; return the
        ``.mri`` Mari wrote."""
        mari = _mari()
        project = self._require()
        folder = os.path.dirname(abs_path)
        stem = os.path.splitext(os.path.basename(abs_path))[0]
        suffix = "-" + stem
        written = os.path.join(folder, "Project%s.mri" % suffix)
        previous_folder = project.backupPath()
        previous_scene = project.metadata(SCENE_KEY) if project.hasMetadata(SCENE_KEY) else ""
        project.setBackupPath(folder)
        project.setMetadata(SCENE_KEY, written)
        try:
            mari.canvases.paintBuffer().bake()
            project.save(ForceSave=True, BackupOptions={"Suffix": suffix})
        finally:
            if not remember:
                project.setBackupPath(previous_folder)
                project.setMetadata(SCENE_KEY, previous_scene)
        if not os.path.isfile(written):
            raise RuntimeError("Mari did not write the backup %s" % written)
        return written

    def _save_as(self, abs_path: str) -> str:
        return self._backup(abs_path, remember=True)

    def _save(self, abs_path: str) -> None:
        self._backup(abs_path, remember=True)

    def save_copy(self, abs_path: str) -> str:
        """The Source extract: a backup in the publish folder; the project keeps saving to
        its work folder."""
        return self._backup(abs_path, remember=False)

    def archive(self, abs_path: str) -> str:
        """The project as one ``.mra`` (TM4's Archive extract). Mari archives only closed
        projects: it is saved, closed, archived and opened again."""
        mari = _mari()
        project = self._require()
        uuid = project.uuid()
        project.save(ForceSave=True)
        project.close(ConfirmIfModified=False)
        try:
            mari.projects.archive(uuid, abs_path)
        finally:
            mari.projects.open(uuid)
        return abs_path

    def open(self, path, force: bool = True) -> None:
        """Restore a backup (``.mri``) or extract an archive (``.mra``), then open it.
        Unsaved changes in the open project are dropped with ``force``; without it Mari
        asks."""
        mari = _mari()
        file_path = os.fspath(path)
        ext = os.path.splitext(file_path)[1].lower()
        if ext not in (".mri", ".mra"):
            raise ValueError("Mari opens .mri backups and .mra archives, not %s" % ext)
        current = self.project()
        if current is not None:
            current.close(ConfirmIfModified=not force)
        if ext == ".mra":
            info = mari.projects.extract(file_path)
        else:
            uuid = backup_uuid(file_path)
            known = uuid and any(p.uuid() == uuid for p in mari.projects.list())
            info = (
                mari.projects.restoreBackup(file_path, uuid)
                if known
                else mari.projects.restoreBackup(file_path)
            )
        mari.projects.open(info.uuid())
        if ext == ".mri":
            opened = self.project()
            if opened is not None:
                opened.setMetadata(SCENE_KEY, file_path)

    def main_window(self):
        from tik_bridge import qt

        _mari().app.activateMainWindow()
        return qt.QtWidgets.QApplication.activeWindow()

    def _capture_thumbnail(self, abs_path: str, width: int, height: int) -> bool:
        """The current canvas without its HUD (TM4's)."""
        if self.project() is None:
            return False
        canvas = _mari().canvases.current()
        if canvas is None:
            return False
        hud = canvas.getDisplayProperty("HUD/RenderHud")
        if hud:
            canvas.setDisplayProperty("HUD/RenderHud", False)
        try:
            return bool(canvas.capture(width, height).save(abs_path))
        finally:
            if hud:
                canvas.setDisplayProperty("HUD/RenderHud", True)

    # -- texture export ---------------------------------------------------------------------

    def geos(self) -> List[Any]:
        return list(_mari().geo.list()) if self.project() is not None else []

    def export_textures(self, folder: str, template: str) -> List[str]:
        """Every channel of every object, through ``template`` (``$ENTITY/$CHANNEL.$UDIM.exr``);
        return the files written."""
        mari = _mari()
        self._require()
        items = []
        for geo in self.geos():
            for channel in geo.channelList():
                item = mari.ExportItem()
                item.setSourceNode(channel.channelNode())
                item.setFileTemplate(template)
                mari.exports.addExportItem(item, geo)
                items.append(item)
        if not items:
            raise RuntimeError("The project has no channel to export.")
        mari.exports.exportTextures(items, folder.replace("\\", "/"), ShowProgressDialog=False)
        written = []
        for root, _dirs, files in os.walk(folder):
            written.extend(os.path.join(root, f) for f in files)
        return sorted(written)

    # -- inputs ------------------------------------------------------------------------------

    def _inputs(self) -> Dict[str, Dict[str, Any]]:
        project = self.project()
        if project is None or not project.hasMetadata(STAMP_KEY):
            return {}
        try:
            inputs = json.loads(str(project.metadata(STAMP_KEY)))
        except ValueError:
            return {}
        return inputs if isinstance(inputs, dict) else {}

    def _set_inputs(self, inputs: Mapping[str, Any]) -> None:
        project = self._require()
        if inputs:
            project.setMetadata(STAMP_KEY, json.dumps(dict(inputs)))
        elif project.hasMetadata(STAMP_KEY):
            project.removeMetadata(STAMP_KEY)

    def _nodes(self) -> List[Input]:
        """The geometries in the project, then the stamped images, in order."""
        nodes = [Input("geo:" + str(g.name()), "geo", str(g.name())) for g in self.geos()]
        for key, stamp in self._inputs().items():
            if key.startswith("image:"):
                path = str(stamp.get("path") or key[6:])
                nodes.append(Input(key, "image", os.path.basename(path), path))
        return nodes

    def iter_input_stamps(self):
        inputs = self._inputs()
        for node in self._nodes():
            stamp = inputs.get(node.key) or {}
            if not stamp.get("id"):
                continue
            node.path = node.path or str(stamp.get("path") or "")
            try:
                number = int(stamp.get("number") or 0)
            except (TypeError, ValueError):
                number = 0
            yield str(stamp["id"]), number, node

    def write_input_stamp(self, node, publish_version_id: str, number: int) -> None:
        inputs = self._inputs()
        stamp = dict(inputs.get(node.key) or {})
        stamp.update(id=str(publish_version_id), number=int(number), path=node.path)
        inputs[node.key] = stamp
        self._set_inputs(inputs)

    def write_ingest_info(self, node, info: Mapping[str, Any]) -> None:
        inputs = self._inputs()
        stamp = dict(inputs.get(node.key) or {})
        stamp["ingest"] = dict(info)
        inputs[node.key] = stamp
        self._set_inputs(inputs)

    def ingest_info(self, node) -> dict:
        info = (self._inputs().get(node.key) or {}).get("ingest")
        return dict(info) if isinstance(info, dict) else {}

    def _geo(self, node):
        for geo in self.geos():
            if "geo:" + str(geo.name()) == node.key:
                return geo
        return None

    def read_input_paths(self) -> List[str]:
        """The files of the geometries' current versions."""
        paths = []
        for geo in self.geos():
            version = geo.currentVersion()
            for path in version.meshPaths() if version is not None else []:
                paths.append(os.path.normpath(str(path)))
        return paths

    def select_nodes(self, nodes) -> None:
        mari = _mari()
        for node in nodes:
            geo = self._geo(node) if isinstance(node, Input) else None
            if geo is not None:
                mari.geo.setCurrent(geo)

    def remove_input(self, node) -> None:
        """Take a geometry out of the project (an image only loses its stamp: it may be
        painted with)."""
        geo = self._geo(node) if node.kind == "geo" else None
        if geo is not None and len(self.geos()) > 1:  # a project keeps one object
            _mari().geo.remove(geo)
        inputs = self._inputs()
        if inputs.pop(node.key, None) is not None:
            self._set_inputs(inputs)

    def replace_input(self, node, abs_path: str) -> bool:
        """A newer mesh becomes a new version of the same object, made current; its paint
        is kept. An image is loaded again instead."""
        geo = self._geo(node) if node.kind == "geo" else None
        if geo is None:
            return False
        path = os.fspath(abs_path)
        folder = os.path.basename(os.path.dirname(path))
        version = os.path.splitext(os.path.basename(path))[0]
        if folder:  # every publish version keeps the same file name in its own v<NNN>
            version = "%s_%s" % (version, folder)
        names = list(geo.versionNames())
        if version not in names or not re.match(r"v\d+$", folder):
            # a v<NNN> folder never changes, so its version is reused; anything else
            # (a LIVE or PROMOTED folder) may hold new content under the same path
            base, count = version, 2
            while version in names:
                version = "%s_%d" % (base, count)
                count += 1
            geo.addVersion([path], version)
        geo.setCurrentVersion(version)
        node.path = path
        return True

    def create_project(self, mesh_path: str, frames: Optional[Mapping[str, Any]] = None):
        """A new project from a mesh with TM4's channels (4K, half float)."""
        mari = _mari()
        current = self.project()
        if current is not None:
            current.close(ConfirmIfModified=False)
        channels = []
        for name, scalar in CHANNELS:
            options = {}
            if scalar:
                config = mari.ColorspaceConfig()
                config.setScalar(True)
                options["ColorspaceSettings"] = config
            channels.append(mari.ChannelInfo(name, 4096, 4096, mari.Image.DEPTH_HALF, **options))
        meta = {}
        for key, option in (("start_frame", "StartFrame"), ("end_frame", "EndFrame")):
            if frames and frames.get(key) is not None:
                meta[option] = frames[key]
        name = os.path.splitext(os.path.basename(mesh_path))[0]
        mari.projects.create(name, os.fspath(mesh_path), channels, [], meta)

    def ingest(
        self,
        abs_path: str,
        publish_version_id: str,
        number: int,
        mode: str = "import",
        frames: Optional[Mapping[str, Any]] = None,
    ):
        """Bring a published mesh or image in and stamp it.

        A mesh starts a project when none is open and is added to the open project
        otherwise. An image goes into the Image Manager. ``frames`` is a new project's
        ``{"start_frame", "end_frame"}`` (TM4 took them from the metadata).
        """
        if mode not in ("reference", "import"):
            raise ValueError("mode must be 'reference' or 'import', not %r" % mode)
        mari = _mari()
        path = os.fspath(abs_path)
        ext = os.path.splitext(path)[1].lower()
        if ext in MESH_EXTENSIONS:
            if self.project() is None:
                self.create_project(path, frames)
                geo = self.geos()[0]
            else:
                loaded = list(mari.geo.load(path) or [])
                if not loaded:
                    raise RuntimeError("Mari could not load %s" % os.path.basename(path))
                geo = loaded[0]
            node = Input("geo:" + str(geo.name()), "geo", str(geo.name()), path)
        elif ext in IMAGE_EXTENSIONS:
            self._require()
            mari.images.load(path)
            node = Input("image:" + path, "image", os.path.basename(path), path)
        else:
            raise ValueError("Mari cannot ingest %s files" % ext)
        self.write_input_stamp(node, publish_version_id, number)
        return node
