"""A stand-in for Krita's ``krita`` module: documents, nodes (paint, group, vector and file
layers), annotations, windows and the notifier, enough for the Krita handler, plugins and
extension."""

from __future__ import annotations

import json
import os
import types
import uuid
from pathlib import Path


class Signal:
    def __init__(self):
        self.slots = []

    def connect(self, slot, *_args):
        self.slots.append(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class InfoObject:
    def __init__(self):
        self.values = {}

    def setProperty(self, key, value):  # noqa: N802
        self.values[key] = value

    def properties(self):
        return dict(self.values)


class Image:
    def __init__(self, width, height):
        self.size = (width, height)

    def save(self, path):
        Path(path).write_bytes(b"thumb %dx%d" % self.size)
        return True


class Node:
    def __init__(self, doc, name, kind="paintlayer", path="", svg=""):
        self.doc = doc
        self._name = name
        self._type = kind
        self._path = path
        self._svg = svg
        self._uid = "{" + str(uuid.uuid4()) + "}"
        self._visible = True
        self.children = []
        self.parent = None
        self.pixels = None
        self.scaling = ("None", "Bicubic")

    def __eq__(self, other):  # libkis compares the node behind the wrapper, and so
        return isinstance(other, Node) and other._uid == self._uid

    __hash__ = None  # its nodes cannot be hashed

    def name(self):
        return self._name

    def type(self):
        return self._type

    def uniqueId(self):  # noqa: N802
        return self._uid

    def visible(self):
        return self._visible

    def childNodes(self):  # noqa: N802
        return list(self.children)

    def addChildNode(self, node, above):  # noqa: N802
        node.parent = self
        self.children.append(node)
        self.doc._modified = True
        return True

    def remove(self):
        self.parent.children.remove(self)
        self.doc._modified = True
        return True

    def path(self):
        return self._path

    def setProperties(self, path, method, scaling_filter):  # noqa: N802
        self._path = path
        self.scaling = (method, scaling_filter)

    def scalingMethod(self):  # noqa: N802
        return self.scaling[0]

    def scalingFilter(self):  # noqa: N802
        return self.scaling[1]

    def resetCache(self):  # noqa: N802
        pass

    def toSvg(self):  # noqa: N802
        return self._svg

    def setPixelData(self, data, x, y, w, h):  # noqa: N802
        self.pixels = (data, x, y, w, h)


class Document:
    def __init__(self, app, name="Untitled", path="", width=1920, height=1080):
        self.app = app
        self.name = name
        self._path = path
        self._modified = False
        self.width_ = width
        self.height_ = height
        self.fps = 24
        self.clip = [0, 100]
        self.playback = [0, 100]
        self.later = {}
        self.time = 7
        self.root = Node(self, "root", "grouplayer")
        self.root.addChildNode(Node(self, "Background"), None)
        self._modified = False
        self.annotations = {}
        self.active = None
        self.batch = []
        self.closed = False
        self.color = ("RGBA", "U8", "sRGB-elle-V2-srgbtrc.icc")

    def fileName(self):  # noqa: N802
        return self._path

    def modified(self):
        return self._modified

    def setModified(self, value):  # noqa: N802
        self._modified = value

    def setBatchmode(self, value):  # noqa: N802
        self.batch.append(value)

    def saveAs(self, path):  # noqa: N802
        if "readonly" in path:
            return False
        Path(path).write_text(json.dumps({"annotations": sorted(self.annotations)}))
        self._path, self._modified = path, False
        return True

    def save(self):
        return self.saveAs(self._path)

    def clone(self):
        copy = Document(self.app, self.name, self._path, self.width_, self.height_)
        copy.annotations = dict(self.annotations)
        self.app.clones.append(copy)
        return copy

    def close(self):
        self.closed = True
        if self in self.app.docs:
            self.app.docs.remove(self)
            self.app.notifier().imageClosed.emit(self._path)  # libkis: sigDocumentRemoved
        return True

    def exportImage(self, path, info):  # noqa: N802
        if "readonly" in path:
            return False
        Path(path).write_text(json.dumps(info.properties()))
        return True

    def thumbnail(self, w, h):
        return Image(w, h)

    def width(self):
        return self.width_

    def height(self):
        return self.height_

    def resolution(self):
        return 144

    def framesPerSecond(self):  # noqa: N802
        return self.fps

    def setFramesPerSecond(self, fps):  # noqa: N802
        self.fps = fps

    def fullClipRangeStartTime(self):  # noqa: N802
        return self.clip[0]

    def fullClipRangeEndTime(self):  # noqa: N802
        return self.clip[1]

    def setFullClipRangeStartTime(self, value):  # noqa: N802
        self.later["clip"] = [value, self.clip[1]]

    def setFullClipRangeEndTime(self, value):  # noqa: N802
        self.later["clip"] = [self.clip[0], value]

    def playBackStartTime(self):  # noqa: N802
        return self.playback[0]

    def playBackEndTime(self):  # noqa: N802
        return self.playback[1]

    def setPlayBackRange(self, start, end):  # noqa: N802
        self.later["playback"] = [start, end - 1]  # libkis takes the length for end - start

    def waitForDone(self):  # noqa: N802
        """Krita 5.3 sets ranges in the background, each from the range it found."""
        self.__dict__.update(self.later)
        self.later = {}

    def currentTime(self):  # noqa: N802
        return self.time

    def topLevelNodes(self):  # noqa: N802
        return self.root.childNodes()

    def rootNode(self):  # noqa: N802
        return self.root

    def createFileLayer(self, name, path, method, scaling_filter="Bicubic"):  # noqa: N802
        node = Node(self, name, "filelayer", path=path)
        node.scaling = (method, scaling_filter)
        return node

    def createNode(self, name, kind):  # noqa: N802
        return Node(self, name, kind)

    def annotationTypes(self):  # noqa: N802
        return list(self.annotations)

    def annotation(self, kind):
        return QByteArray(self.annotations[kind][1])

    def setAnnotation(self, kind, description, data):  # noqa: N802
        self.annotations[kind] = (description, bytes(data))
        self._modified = True

    def removeAnnotation(self, kind):  # noqa: N802
        self.annotations.pop(kind, None)

    def setActiveNode(self, node):  # noqa: N802
        self.active = node

    def refreshProjection(self):  # noqa: N802
        pass

    def colorModel(self):  # noqa: N802
        return self.color[0]

    def colorDepth(self):  # noqa: N802
        return self.color[1]

    def colorProfile(self):  # noqa: N802
        return self.color[2]

    def setColorSpace(self, model, depth, profile):  # noqa: N802
        self.color = (model, depth, profile)
        return True

    def pixelData(self, x, y, w, h):  # noqa: N802
        return QByteArray(b"pixels %s %dx%d" % (self.color[1].encode(), w, h))


class QByteArray:
    def __init__(self, data=b""):
        self._data = bytes(data)

    def data(self):
        return self._data


class View:
    def __init__(self, doc):
        self.doc = doc
        self.messages = []

    def document(self):
        return self.doc

    def showFloatingMessage(self, message, icon, timeout, priority):  # noqa: N802
        self.messages.append(message)


class Window:
    def __init__(self):
        self._views = []
        self.actions = []
        self.active = None
        self.menu_bar = None

    def views(self):
        return list(self._views)

    def addView(self, doc):  # noqa: N802
        view = View(doc)
        self._views.append(view)
        self.active = view
        return view

    def activate(self, view):
        self.active = view

    def activeView(self):  # noqa: N802
        return self.active

    def qwindow(self):
        return None

    def createAction(self, name, label, location):  # noqa: N802
        action = types.SimpleNamespace(
            name=name, label=label, location=location, triggered=Signal()
        )
        self.actions.append(action)
        return action


class Notifier:
    def __init__(self):
        self.active = False
        self.imageCreated = Signal()  # noqa: N815
        self.imageSaved = Signal()  # noqa: N815
        self.imageClosed = Signal()  # noqa: N815
        self.viewCreated = Signal()  # noqa: N815

    def setActive(self, value):  # noqa: N802
        self.active = value


class Krita:
    _instance = None

    def __init__(self, version="5.2.6"):
        self._version = version
        self.docs = []
        self.active = None
        self.window = Window()
        self._notifier = Notifier()
        self.extensions = []
        self.clones = []

    @classmethod
    def instance(cls):
        return cls._instance

    def version(self):
        return self._version + " (git abc)"

    def activeDocument(self):  # noqa: N802
        return self.active

    def setActiveDocument(self, doc):  # noqa: N802
        self.active = doc

    def documents(self):
        return list(self.docs)

    def new_document(self, name="Untitled", path=""):
        doc = Document(self, name, path)
        self.docs.append(doc)
        self.active = doc
        self.window.addView(doc)
        return doc

    def openDocument(self, path):  # noqa: N802
        if not os.path.exists(path):
            return None
        doc = Document(self, os.path.basename(path), path)
        self.docs.append(doc)
        self._notifier.imageCreated.emit(doc)  # libkis: sigDocumentAdded
        return doc

    def activeWindow(self):  # noqa: N802
        return self.window

    def windows(self):
        return [self.window]

    def notifier(self):
        return self._notifier

    def addExtension(self, extension):  # noqa: N802
        self.extensions.append(extension)
        extension.setup()


class Extension:
    def __init__(self, parent):
        self.parent = parent


def make_krita(version="5.2.6"):
    module = types.ModuleType("krita")
    module.Krita = Krita
    module.InfoObject = InfoObject
    module.Extension = Extension
    Krita._instance = Krita(version)
    return module
