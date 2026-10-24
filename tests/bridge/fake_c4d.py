"""A stand-in for Cinema 4D's ``c4d``: documents with objects, data containers, times,
render data, savers, merging, the plugin registry and the menu resource, enough for the
Cinema 4D handler, plugins and plugin file. A saved ``.c4d`` is JSON of its objects."""

from __future__ import annotations

import json
import os
import sys
import types

Onull, Oxref, Oalembicgenerator, Ocube = 5140, 1025766, 1028083, 5159
ID_CA_XREF_FILE, ALEMBIC_PATH = 1000, 1001
RDATA_XRES, RDATA_YRES, RDATA_RENDERENGINE = 300, 301, 302
RDATA_RENDERENGINE_PREVIEWHARDWARE = 300001061
FORMAT_C4DEXPORT, FORMAT_ABCEXPORT, FORMAT_FBX_EXPORT, FORMAT_OBJ2EXPORT = 1, 2, 3, 4
FORMAT_USDEXPORT = 5
ABCEXPORT_SELECTION_ONLY, FBXEXPORT_SELECTION_ONLY = 10, 11
ABCEXPORT_FRAME_START, ABCEXPORT_FRAME_END = 12, 13
USDEXPORTER_FILEFORMAT, USDEXPORTER_FILEFORMAT_USDA, USDEXPORTER_FILEFORMAT_USDC = 20, 0, 1
SAVEDOCUMENTFLAGS_NONE, SAVEDOCUMENTFLAGS_DONTADDTORECENTLIST = 0, 1
COPYFLAGS_NONE = 0
SCENEFILTER_OBJECTS, SCENEFILTER_MATERIALS, SCENEFILTER_MERGESCENE = 1, 2, 4
SELECTION_NEW, SELECTION_ADD = 0, 1
BIT_ACTIVE = 2
GETACTIVEOBJECTFLAGS_NONE = 0
PLUGINTYPE_SCENESAVER = 8
MSG_RETRIEVEPRIVATEDATA = 1018
RENDERFLAGS_EXTERNAL, RENDERRESULT_OK = 2, 0
FILTER_JPG, IMAGERESULT_OK = 1104, 1
ASSETDATA_FLAG_NONE = 0
EVMSG_CHANGE = 604
C4DPL_BUILDMENU, C4DPL_PROGRAM_STARTED = 1001, 1002
MENURESOURCE_SUBTITLE, MENURESOURCE_COMMAND, MENURESOURCE_SUBMENU = 2, 1, 3


class BaseTime:
    def __init__(self, frame, fps=30):
        self.frame, self.fps = float(frame), fps

    def GetFrame(self, fps):  # noqa: N802
        return int(round(self.frame * fps / self.fps))


class BaseContainer:
    def __init__(self):
        self.data = {}
        self.items = []

    def GetString(self, key):  # noqa: N802
        return self.data.get(key, "")

    def SetString(self, key, value):  # noqa: N802
        self.data[key] = value

    def InsData(self, key, value):  # noqa: N802
        self.items.append((key, value))

    def GetClone(self, flags=0):  # noqa: N802
        copy = BaseContainer()
        copy.data = dict(self.data)
        return copy

    def __getitem__(self, key):
        return self.data.get(key, 0)

    def __setitem__(self, key, value):
        self.data[key] = value


class BaseObject:
    def __init__(self, kind=Ocube, name=""):
        self.kind = kind
        self.name = name or {Onull: "Null", Oxref: "XRef"}.get(kind, "Object")
        self.container = BaseContainer()
        self.params = {}
        self.parent = None
        self.kids = []
        self.doc = None

    def GetType(self):  # noqa: N802
        return self.kind

    def GetName(self):  # noqa: N802
        return self.name

    def SetName(self, name):  # noqa: N802
        self.name = name

    def GetDataInstance(self):  # noqa: N802
        return self.container

    def __getitem__(self, key):
        return self.params.get(key, "")

    def __setitem__(self, key, value):
        self.params[key] = value

    def _siblings(self):
        return self.parent.kids if self.parent is not None else self.doc.objects

    def GetDown(self):  # noqa: N802
        return self.kids[0] if self.kids else None

    def GetNext(self):  # noqa: N802
        siblings = self._siblings()
        index = siblings.index(self)
        return siblings[index + 1] if index + 1 < len(siblings) else None

    def Remove(self):  # noqa: N802
        self._siblings().remove(self)
        self.parent = None

    def InsertUnderLast(self, parent):  # noqa: N802
        self.parent, self.doc = parent, parent.doc
        parent.kids.append(self)

    def to_json(self):
        return {
            "kind": self.kind,
            "name": self.name,
            "data": {str(k): v for k, v in self.container.data.items()},
            "params": {str(k): v for k, v in self.params.items()},
            "kids": [k.to_json() for k in self.kids],
        }

    @classmethod
    def from_json(cls, data, doc, parent=None):
        obj = cls(data["kind"], data["name"])
        obj.container.data = {int(k): v for k, v in data["data"].items()}
        obj.params = {int(k): v for k, v in data["params"].items()}
        obj.doc, obj.parent = doc, parent
        obj.kids = [cls.from_json(k, doc, obj) for k in data["kids"]]
        return obj


class BaseMaterial:
    def __init__(self, name="Mat"):
        self.name = name
        self.bits = set()

    def GetName(self):  # noqa: N802
        return self.name

    def SetBit(self, bit):  # noqa: N802
        self.bits.add(bit)

    def DelBit(self, bit):  # noqa: N802
        self.bits.discard(bit)


class BaseShader:
    def __init__(self, main=None):
        self.main = main

    def GetMain(self):  # noqa: N802
        return self.main


class BaseTag:
    def __init__(self, obj=None):
        self.obj = obj

    def GetObject(self):  # noqa: N802
        return self.obj

    def GetMain(self):  # noqa: N802
        return self.obj


class BaseDocument:
    def __init__(self):
        self.path, self.name = "", "Untitled 1"
        self.changed = False
        self.fps = 25
        self.times = {"min": 0, "max": 90, "loop_min": 0, "loop_max": 90, "now": 7}
        self.render = BaseContainer()
        self.render.data = {RDATA_XRES: 1280.0, RDATA_YRES: 720.0}
        self.objects = []
        self.active = []
        self.materials = []
        self.alive = True

    def IsAlive(self):  # noqa: N802
        return self.alive

    def GetDocumentPath(self):  # noqa: N802
        return self.path

    def GetDocumentName(self):  # noqa: N802
        return self.name

    def SetDocumentPath(self, path):  # noqa: N802 - like Cinema 4D, renaming marks it changed
        self.path = path
        self.changed = True

    def SetDocumentName(self, name):  # noqa: N802
        self.name = name
        self.changed = True

    def GetChanged(self):  # noqa: N802
        return self.changed

    def SetChanged(self):  # noqa: N802 - Cinema 4D 2025 takes no value: it marks it changed
        self.changed = True

    def GetFps(self):  # noqa: N802
        return self.fps

    def SetFps(self, fps):  # noqa: N802
        self.fps = fps

    def _time(key):  # noqa: N805
        def get(self):
            return BaseTime(self.times[key], self.fps)

        def put(self, value):
            self.times[key] = value.GetFrame(self.fps)

        return get, put

    GetMinTime, SetMinTime = _time("min")
    GetMaxTime, SetMaxTime = _time("max")
    GetLoopMinTime, SetLoopMinTime = _time("loop_min")
    GetLoopMaxTime, SetLoopMaxTime = _time("loop_max")
    GetTime, SetTime = _time("now")

    def GetActiveRenderData(self):  # noqa: N802
        render = self.render

        class RenderData:
            def __getitem__(self, key):
                return render[key]

            def __setitem__(self, key, value):
                render[key] = value

            def GetDataInstance(self):  # noqa: N802
                return render

        return RenderData()

    def GetFirstObject(self):  # noqa: N802
        return self.objects[0] if self.objects else None

    def InsertObject(self, obj):  # noqa: N802
        obj.doc, obj.parent = self, None
        self.objects.insert(0, obj)
        self.changed = True

    def GetActiveObjects(self, flags):  # noqa: N802
        return list(self.active)

    def SetActiveObject(self, obj, mode):  # noqa: N802
        if obj is not None and not isinstance(obj, BaseObject):
            raise TypeError("argument 1 must be c4d.BaseObject")
        if mode == SELECTION_NEW:
            self.active = []
        if obj is not None:
            self.active.append(obj)

    def InsertMaterial(self, mat):  # noqa: N802
        self.materials.append(mat)

    def GetMaterials(self):  # noqa: N802
        return list(self.materials)

    @property
    def active_materials(self):
        return [m for m in self.materials if BIT_ACTIVE in m.bits]

    def SetActiveMaterial(self, mat, mode):  # noqa: N802
        if not isinstance(mat, BaseMaterial):
            raise TypeError("argument 1 must be c4d.BaseMaterial")
        if mode == SELECTION_NEW:
            for other in self.materials:
                other.DelBit(BIT_ACTIVE)
        mat.SetBit(BIT_ACTIVE)

    def GetClone(self, flags):  # noqa: N802
        clone = BaseDocument()
        clone.objects = [BaseObject.from_json(o.to_json(), clone) for o in self.objects]
        return clone

    def to_json(self):
        return {"fps": self.fps, "objects": [o.to_json() for o in self.objects]}


class DocumentWrapper:
    """What Cinema 4D's ``GetActiveDocument`` really returns: a new wrapper on every call,
    equal (``==``) to another wrapper of the same document but never the same object."""

    def __init__(self, doc):
        self.doc = doc

    def __getattr__(self, name):
        return getattr(self.doc, name)

    def __eq__(self, other):
        return self.doc is getattr(other, "doc", other)

    def __ne__(self, other):
        return not self == other

    __hash__ = None


class Saver:
    def __init__(self):
        self.options = BaseContainer()

    def Message(self, kind, data):  # noqa: N802
        data["imexporter"] = self.options


class Documents:
    def __init__(self):
        self.open = [BaseDocument()]
        self.active = self.open[0]
        self.saved = []
        self.savers = {f: Saver() for f in (FORMAT_ABCEXPORT, FORMAT_FBX_EXPORT, FORMAT_USDEXPORT)}
        self.assets = []

    def GetActiveDocument(self):  # noqa: N802
        return self.active

    def SaveDocument(self, doc, path, flags, fmt):  # noqa: N802
        if not os.path.isdir(os.path.dirname(path) or "."):
            return False
        if fmt == FORMAT_ABCEXPORT:  # like 2025: the frame range is plain frame numbers
            for key in (ABCEXPORT_FRAME_START, ABCEXPORT_FRAME_END):
                if isinstance(self.savers[fmt].options.data.get(key, 0), BaseTime):
                    raise TypeError("__setitem__ expected int or bool, not c4d.BaseTime")
        if fmt == FORMAT_USDEXPORT:  # like 2025: the extension follows the file format
            usda = self.savers[fmt].options.data.get(USDEXPORTER_FILEFORMAT)
            path = os.path.splitext(path)[0] + (
                ".usda" if usda == USDEXPORTER_FILEFORMAT_USDA else ".usdc"
            )
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(dict(doc.to_json(), format=fmt), handle)
        self.saved.append((path, fmt, flags))
        doc.changed = False
        return True

    def LoadFile(self, path):  # noqa: N802
        if not os.path.isfile(path):
            return False
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        doc = BaseDocument()
        doc.path, doc.name = os.path.split(path)
        doc.fps = data.get("fps", 25)
        doc.objects = [BaseObject.from_json(o, doc) for o in data.get("objects", [])]
        self.open.append(doc)
        self.active = doc
        return True

    def KillDocument(self, doc):  # noqa: N802
        doc = getattr(doc, "doc", doc)
        if not doc.alive:
            raise ReferenceError("the object is not alive")
        doc.alive = False
        self.open.remove(doc)

    def MergeDocument(self, doc, path, flags):  # noqa: N802
        if not os.path.isfile(path):
            return False
        doc.objects.insert(0, BaseObject(Ocube, os.path.basename(path) + "_mesh"))
        doc.objects[0].doc = doc
        return True

    def IsolateObjects(self, doc, objects):  # noqa: N802
        isolated = BaseDocument()
        isolated.objects = [BaseObject.from_json(o.to_json(), isolated) for o in objects]
        return isolated

    def RenderDocument(self, doc, settings, bitmap, flags):  # noqa: N802
        bitmap.size = (settings[RDATA_XRES], settings[RDATA_YRES])
        return RENDERRESULT_OK

    def GetAllAssetsNew(self, doc, all_, path, flags, out):  # noqa: N802
        out.extend(self.assets)
        return 1


class BaseBitmap:
    def Init(self, width, height):  # noqa: N802
        self.size = (width, height)

    def Save(self, path, kind):  # noqa: N802
        with open(path, "wb") as handle:
            handle.write(b"\xff\xd8jpg")
        return IMAGERESULT_OK


def install(monkeypatch, version=2025100):
    c4d = types.ModuleType("c4d")
    for name, value in globals().items():
        if name.isupper() or name.startswith(("O", "ID_", "ALEMBIC_")):
            setattr(c4d, name, value)
    c4d.BaseTime, c4d.BaseObject, c4d.BaseContainer = BaseTime, BaseObject, BaseContainer
    c4d.BaseMaterial, c4d.BaseShader, c4d.BaseTag = BaseMaterial, BaseShader, BaseTag
    c4d.GetC4DVersion = lambda: version
    c4d.documents = Documents()
    c4d.events = []
    c4d.EventAdd = lambda *a: c4d.events.append("event")
    c4d.status = []
    c4d.StatusSetText = c4d.status.append
    c4d.special = []
    c4d.SpecialEventAdd = c4d.special.append
    c4d.bitmaps = types.SimpleNamespace(BaseBitmap=BaseBitmap)
    c4d.threading = types.SimpleNamespace(GeIsMainThread=lambda: True)
    menu = BaseContainer()
    c4d.menu = menu
    c4d.dialogs = []
    c4d.answers = []
    c4d.gui = types.SimpleNamespace(
        GetMenuResource=lambda name: menu,
        MessageDialog=c4d.dialogs.append,
        InputDialog=lambda title, text: c4d.answers.pop(0) if c4d.answers else None,
    )
    registered = {}

    class CommandData:
        pass

    class MessageData:
        pass

    def register(kind):
        def add(id, str, info, dat, icon=None, help=""):  # noqa: A002
            registered[id] = (kind, str, dat)
            return True

        return add

    c4d.registered = registered
    c4d.plugins = types.SimpleNamespace(
        CommandData=CommandData,
        MessageData=MessageData,
        RegisterCommandPlugin=register("command"),
        RegisterMessagePlugin=register("message"),
        FindPlugin=lambda fmt, kind: c4d.documents.savers.get(fmt),
    )
    monkeypatch.setitem(sys.modules, "c4d", c4d)
    return c4d
