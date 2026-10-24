"""A scripted fake ``pymxs`` for the 3ds Max handler, setup and plugin tests.

``make_pymxs()`` returns a module whose ``runtime`` keeps a scene of nodes (name, parent,
layer, user properties, base object), the time range, the selection and the viewport.
Exporters write a file listing the selected nodes; importers, merges and XRefs add
nodes; exporter and importer option objects take only the options a given 3ds Max
version has, so the handler's version filter runs for real. ``rt.fail`` names an
exporter or importer whose next run fails.
"""

from __future__ import annotations

import os
import types
from pathlib import Path


class Name(str):
    """A MAXScript name (``#ogawa``)."""


class Time:
    def __init__(self, frame):
        self.frame = float(frame)


class Interval:
    def __init__(self, start, end):
        self.start, self.end = Time(start), Time(end)


class Options:
    """An exporter's options: setting an option this version lacks raises."""

    def __init__(self, names):
        object.__setattr__(self, "_names", set(names))
        object.__setattr__(self, "values", {})

    def __setattr__(self, key, value):
        if key not in self._names:
            raise AttributeError(f"Unknown property: {key}")
        self.values[key] = value

    def __getattr__(self, key):
        try:
            return self.values[key]
        except KeyError:
            raise AttributeError(key) from None


class Base:
    """A node's base object; ``filename`` (XRef) or ``source`` (Alembic) when it reads a
    file."""

    def __init__(self, kind="Editable_Poly", **attrs):
        self.kind = kind
        self.__dict__.update(attrs)


class Layer:
    def __init__(self, name):
        self.name, self.nodes = name, []

    def addNode(self, node):  # noqa: N802
        if node.layer is not None and node in node.layer.nodes:
            node.layer.nodes.remove(node)
        node.layer = self
        self.nodes.append(node)


class Node:
    def __init__(self, rt, name, parent=None, kind="geometry", base=None, hidden=False):
        rt._handle += 1
        self.handle = rt._handle
        self.name = name
        self.parent = parent
        self.children = []
        self.kind = kind
        self.baseObject = base or Base()
        self.isHidden = hidden
        self.props = {}
        self.layer = None
        rt.layers["0"].addNode(self)
        if parent is not None:
            parent.children.append(self)

    def __repr__(self):
        return f"$'{self.name}'"


class Bitmap:
    def __init__(self, width, height, filename=""):
        self.width, self.height, self.filename = width, height, filename


class Runtime(types.SimpleNamespace):
    """``pymxs.runtime``."""

    @property
    def geometry(self):
        return [n for n in self.objects if n.kind == "geometry"]

    @property
    def cameras(self):
        return [n for n in self.objects if n.kind in ("camera", "target")]


def make_pymxs(year=2025):
    rt = Runtime()
    rt.calls = []
    rt.fail = None
    rt._handle = 0
    rt.layers = {"0": Layer("0")}
    rt.objects = []
    rt.selection = []
    rt.maxFilePath, rt.maxFileName = "", ""
    rt.dirty = False
    rt.animationRange = Interval(0, 100)
    rt.frameRate = 30
    rt.renderWidth, rt.renderHeight = 1920, 1080
    rt.sliderTime = Time(12)
    rt.net_server = False
    rt.textures = []
    rt.xref_files = []
    rt.messages, rt.prompts, rt.macros = [], [], []
    rt.Name = Name
    rt.interval = Interval
    rt.color = lambda *a: ("color", a)
    rt.point2 = lambda *a: ("point2", a)
    rt.maxVersion = lambda: [(year - 1998) * 1000, 52, 0]
    rt.isNetServer = lambda: rt.net_server
    rt.getSaveRequired = lambda: rt.dirty
    rt.quiet = False  # 3dsmaxbatch: true, and getSaveRequired() never turns true
    rt.GetQuietMode = lambda: rt.quiet
    rt.isProperty = lambda obj, name: hasattr(obj, name)
    rt.uniqueName = lambda name: name + "001"
    rt.TargetObject = "TargetObject"
    rt.BitmapTexture = "BitmapTexture"

    def add(name, parent=None, **kw):
        node = Node(rt, name, parent, **kw)
        rt.objects.append(node)
        return node

    rt.add = add

    # -- nodes and selection ------------------------------------------------------------

    def descendants_first(nodes):
        return list(nodes)

    def select(nodes):
        for node in nodes if isinstance(nodes, list) else [nodes]:
            if node not in rt.selection:
                rt.selection.append(node)

    rt.select = select
    rt.clearSelection = lambda: rt.selection.clear()

    def delete(nodes):
        for node in descendants_first(nodes if isinstance(nodes, list) else [nodes]):
            if node in rt.objects:
                rt.objects.remove(node)
                node.layer.nodes.remove(node)
                if node.parent is not None and node in node.parent.children:
                    node.parent.children.remove(node)
            if node in rt.selection:
                rt.selection.remove(node)

    rt.delete = delete
    rt.getNodeByName = lambda name: next((n for n in rt.objects if n.name == name), None)
    rt.isKindOf = lambda node, kind: node.kind == "target" and kind == rt.TargetObject

    def setUserProp(node, key, value):  # noqa: N802
        node.props[key] = value

    def getUserProp(node, key):  # noqa: N802
        value = node.props.get(key)
        # 3ds Max reads numbers back as numbers.
        if isinstance(value, str) and value.isdigit():
            return int(value)
        return value

    rt.setUserProp, rt.getUserProp = setUserProp, getUserProp

    rt.LayerManager = types.SimpleNamespace(
        getLayerFromName=lambda name: rt.layers.get(name),
        newLayerFromName=lambda name: rt.layers.setdefault(name, Layer(name)),
    )

    # -- files ----------------------------------------------------------------------------

    def saveMaxFile(path, quiet=False, clearNeedSaveFlag=True, useNewFile=True):  # noqa: N802,N803
        rt.calls.append(("saveMaxFile", path, clearNeedSaveFlag, useNewFile))
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text("MAX " + ",".join(n.name for n in rt.objects))
        if useNewFile:
            rt.maxFilePath, rt.maxFileName = os.path.dirname(path) + os.sep, os.path.basename(path)
        if clearNeedSaveFlag:
            rt.dirty = False
        return True

    def loadMaxFile(path, useFileUnits=False, quiet=False):  # noqa: N802,N803
        rt.calls.append(("loadMaxFile", path))
        rt.maxFilePath, rt.maxFileName = os.path.dirname(path) + os.sep, os.path.basename(path)
        rt.dirty = False
        return True

    rt.saveMaxFile, rt.loadMaxFile = saveMaxFile, loadMaxFile

    def mergeMaxFile(path, *names, quiet=False):  # noqa: N802
        rt.calls.append(("mergeMaxFile", path, tuple(names)))
        top = add("set_root")
        add("chair", parent=top)
        return True

    rt.mergeMaxFile = mergeMaxFile
    rt.getMAXFileObjectNames = lambda path, quiet=False: ["box01", "box02"]

    def addNewXRefObject(path, names):  # noqa: N802
        for name in names:
            add(name, base=Base("XRefObject", filename=path))

    rt.xrefs = types.SimpleNamespace(
        addNewXRefObject=addNewXRefObject,
        getXRefFileCount=lambda: len(rt.xref_files),
        getXRefFile=lambda i: types.SimpleNamespace(filename=rt.xref_files[i - 1]),
    )
    rt.objXRefMgr = types.SimpleNamespace(
        UpdateAllRecords=lambda: rt.calls.append(("UpdateAllRecords",))
    )
    rt.getClassInstances = lambda kind: list(rt.textures)

    # -- exporters and importers ------------------------------------------------------------

    alembic_export = [
        "CoordinateSystem",
        "ArchiveType",
        "ParticleAsMesh",
        "ShapeSuffix",
        "SamplesPerFrame",
        "Hidden",
        "Normals",
        "VertexColors",
        "ExtraChannels",
        "Velocity",
        "MaterialIDs",
        "Visibility",
        "LayerName",
        "MaterialName",
        "ObjectID",
        "AnimTimeRange",
        "StartFrame",
        "EndFrame",
    ] + (["CustomAttributes"] if year >= 2025 else [])
    rt.AlembicExport = Options(alembic_export)
    rt.AlembicImport = Options(
        [
            "CoordinateSystem",
            "ImportToRoot",
            "FitTimeRange",
            "SetStartTime",
            "UVs",
            "Normals",
            "VertexColors",
            "ExtraChannels",
            "Velocity",
            "MaterialIDs",
            "Visibility",
            "ShapeSuffix",
        ]
    )
    rt.Alembic_Export, rt.FBXEXP, rt.STL_Export = "Alembic_Export", "FBXEXP", "STL_Export"
    rt.Alembic_Import, rt.FBXIMP, rt.STL_Import = "Alembic_Import", "FBXIMP", "STL_Import"
    rt.fbx_export, rt.fbx_import = [], []

    def FBXExporterSetParam(key, value=None):  # noqa: N802
        if key == "ResetExport":
            rt.fbx_export.clear()
        else:
            rt.fbx_export.append((str(key), value))

    def FBXImporterSetParam(key, value=None):  # noqa: N802
        if key == "ResetImport":
            rt.fbx_import.clear()
        else:
            rt.fbx_import.append((str(key), value))

    rt.FBXExporterSetParam, rt.FBXImporterSetParam = FBXExporterSetParam, FBXImporterSetParam

    def write_selected(path, using):
        if rt.fail == using:
            rt.fail = None
            return False
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(
            f"{using} {','.join(n.name for n in rt.selection)} "
            f"{rt.animationRange.start.frame:g}-{rt.animationRange.end.frame:g}"
        )
        return True

    def exportFile(path, prompt, selectedOnly=False, using=None):  # noqa: N802,N803
        rt.calls.append(("exportFile", path, selectedOnly, using))
        if selectedOnly and using == rt.STL_Export:
            return False  # 3ds Max's STL exporter refuses it (it writes the selection)
        return write_selected(path, using)

    def importFile(path, prompt, using=None):  # noqa: N802
        rt.calls.append(("importFile", path, using))
        if rt.fail == using:
            rt.fail = None
            return False
        stem = Path(path).stem
        if using == rt.Alembic_Import:
            top = add(stem + "_abc", base=Base("AlembicContainer"))
            add("pCube1", parent=top, base=Base("AlembicObject", source=path))
        else:
            top = add(stem + "_root")
            add(stem + "_mesh", parent=top)
        return True

    rt.exportFile, rt.importFile = exportFile, importFile

    usd_export = [
        "Meshes",
        "Shapes",
        "Lights",
        "Cameras",
        "Skin",
        "Morpher",
        "Materials",
        "ShadingMode",
        "AllMaterialTargets",
        "HiddenObjects",
        "UseUSDVisibility",
        "FileFormat",
        "Normals",
        "UpAxis",
        "TimeMode",
        "StartFrame",
        "EndFrame",
        "SamplesPerFrame",
        "RootPrimPath",
    ] + (["BakeObjectOffsetTransform", "PreserveEdgeOrientation"] if year >= 2025 else [])
    rt.usd_options = []

    def usd_options():
        options = Options(usd_export)
        rt.usd_options.append(options)
        return options

    def usd_export_file(path, exportOptions=None, contentSource=None):  # noqa: N803
        rt.calls.append(("USDExporter.ExportFile", path, str(contentSource)))
        return write_selected(path, "USDExporter")

    def usd_import_file(path, importOptions=None):  # noqa: N803
        rt.calls.append(("USDImporter.ImportFile", path, dict(importOptions.values)))
        add(Path(path).stem + "_stage")
        return True

    rt.USDExporter = types.SimpleNamespace(createOptions=usd_options, ExportFile=usd_export_file)
    rt.USDImporter = types.SimpleNamespace(
        createOptions=lambda: Options(["Materials", "TimeMode"]), ImportFile=usd_import_file
    )

    # -- viewport and bitmaps -------------------------------------------------------------------

    view = types.SimpleNamespace(camera=None, type=Name("view_persp_user"), tm="user tm")
    rt.view = view
    rt.captures = []

    def set_camera(node):
        view.camera = node
        view.type = Name("view_camera")

    def set_type(kind):
        view.camera, view.type = None, kind

    rt.viewport = types.SimpleNamespace(
        getCamera=lambda: view.camera,
        getType=lambda: view.type,
        getTM=lambda: view.tm,
        setCamera=set_camera,
        setType=set_type,
        setTM=lambda tm: setattr(view, "tm", tm),
    )
    rt.completeRedraw = lambda: None
    rt.gw = types.SimpleNamespace(getViewportDib=lambda: Bitmap(1600, 900))
    rt.bitmap = lambda w, h, color=None: Bitmap(w, h)
    rt.copies = []  # (source size, target size) of each bitmap copy
    rt.copy = lambda source, target: rt.copies.append(
        ((source.width, source.height), (target.width, target.height))
    )
    rt.pasteBitmap = lambda *a: None
    rt.close = lambda bitmap: None

    def save(bitmap):
        rt.captures.append(
            (
                Path(bitmap.filename).name,
                view.camera.name if view.camera else None,
                rt.sliderTime if isinstance(rt.sliderTime, int) else None,
                (bitmap.width, bitmap.height),
            )
        )
        Path(bitmap.filename).write_bytes(b"image")

    rt.save = save

    # -- user interface --------------------------------------------------------------------------

    rt.messageBox = lambda message, title="": rt.messages.append(message)
    rt.displayTempPrompt = lambda message, ms: rt.prompts.append(message)
    rt.execute = lambda text: rt.macros.append(text)
    rt.callback_scripts = []

    def add_script(event, script, id=None):  # noqa: A002
        rt.callback_scripts.append((str(event), script, str(id)))

    def remove_scripts(id=None):  # noqa: A002
        rt.callback_scripts[:] = [c for c in rt.callback_scripts if c[2] != str(id)]

    rt.menu_bar = types.SimpleNamespace(submenus=[])

    def create_sub_menu(menu_id, title):
        menu = types.SimpleNamespace(id=menu_id, title=title, actions=[])
        menu.CreateAction = lambda item_id, table, macro: menu.actions.append((table, macro))
        rt.menu_bar.submenus.append(menu)
        return menu

    rt.menu_bar.CreateSubMenu = create_sub_menu
    rt.callbacks = types.SimpleNamespace(
        addScript=add_script,
        removeScripts=remove_scripts,
        notificationParam=lambda: types.SimpleNamespace(mainMenuBar=rt.menu_bar),
    )
    rt.menuMan = make_menu_man()
    # The project folder: 3ds Max reads a relative asset path from under it.
    rt.project_folder = "C:/max/projects/default"
    rt.pathConfig = types.SimpleNamespace(
        getDir=lambda name: "C:/max/scripts",
        getCurrentProjectFolder=lambda: rt.project_folder,
        setCurrentProjectFolder=lambda path: setattr(rt, "project_folder", path),
        isAbsolutePath=os.path.isabs,
        convertPathToAbsolute=lambda path: os.path.join(rt.project_folder, path),
    )

    module = types.ModuleType("pymxs")
    module.runtime = rt
    return module


def make_menu_man():
    """3ds Max 2024's ``menuMan``: menus with titled items."""

    class Item:
        def __init__(self, title, menu=None):
            self.title, self.menu = title, menu

        def getTitle(self):  # noqa: N802
            return self.title

    class Menu:
        def __init__(self, title):
            self.title, self.items = title, []

        def addItem(self, item, position):  # noqa: N802
            self.items.append(item)

        def numItems(self):  # noqa: N802
            return len(self.items)

        def getItem(self, index):  # noqa: N802
            return self.items[index - 1]

        def removeItemByPosition(self, index):  # noqa: N802
            del self.items[index - 1]

    main = Menu("Main")
    registered = {}

    def create_menu(title):
        registered[title] = Menu(title)
        return registered[title]

    return types.SimpleNamespace(
        main=main,
        registered=registered,
        getMainMenuBar=lambda: main,
        findMenu=lambda title: registered.get(title),
        unRegisterMenu=lambda menu: registered.pop(menu.title, None),
        createMenu=create_menu,
        createActionItem=lambda macro, category: Item(f"{category}`{macro}"),
        createSubMenuItem=lambda title, menu: Item(title, menu),
        updateMenuBar=lambda: None,
    )
