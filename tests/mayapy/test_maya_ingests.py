"""The built-in Maya ingestors (TM5-33) on real scenes. Runs only under mayapy.

Each test writes its input file from a fresh scene (a cube exported to .ma, .abc, .fbx,
.usd or .stl, or a small PNG), starts a new scene, brings the file in through
``run_ingest`` and checks that nodes arrived and that ``MayaHandler.iter_input_stamps``
reads the input stamp back.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest

PV = "pv-cube"
NUMBER = 3


def _plugin_or_skip(cmds, plugin):
    try:
        if not cmds.pluginInfo(plugin, query=True, loaded=True):
            cmds.loadPlugin(plugin, quiet=True)
    except RuntimeError:
        pytest.skip(f"Maya plug-in {plugin} is not available")
    if not cmds.pluginInfo(plugin, query=True, loaded=True):
        pytest.skip(f"Maya plug-in {plugin} is not available")


def _cube(cmds, name="box"):
    transform = cmds.polyCube(name=name)[0]
    cmds.setKeyframe(transform, attribute="translateY", time=1, value=0)
    cmds.setKeyframe(transform, attribute="translateY", time=10, value=5)
    return transform


def _export(cmds, path: Path, file_type: str) -> Path:
    """Export a cube scene to ``path`` and start a new scene."""
    cmds.file(new=True, force=True)
    cube = _cube(cmds)
    path = Path(path)
    posix = path.as_posix()
    if file_type == "abc":
        cmds.AbcExport(jobArg=f"-frameRange 1 10 -uvWrite -root |{cube} -file {posix}")
    elif file_type == "usd":
        cmds.select(cube, replace=True)
        cmds.mayaUSDExport(file=posix, selection=True)
    elif file_type == "STLExport":
        cmds.select(cube, replace=True)
        cmds.file(posix, exportSelected=True, type=file_type, force=True)
    else:
        cmds.file(posix, exportAll=True, type=file_type, force=True)
    cmds.file(new=True, force=True)
    assert path.is_file(), path
    return path


def _png(path: Path, width=4, height=2) -> Path:
    """A tiny grey RGB PNG, written with the stdlib."""

    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    raw = b"".join(b"\x00" + b"\x80\x80\x80" * width for _ in range(height))
    data = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
    path.write_bytes(data)
    return path


def _ingest(registry, context, name, path, role, mode="import", category="", **request):
    from tik_manager5.plugins import IngestRequest, run_ingest

    ingestor = registry.get("ingestor", name, "maya").plugin()
    req = IngestRequest(PV, NUMBER, role, Path(path), mode=mode, **request)
    stamp = run_ingest(ingestor, req, context(category=category))
    assert (stamp.publish_version_id, stamp.number) == (PV, NUMBER)
    return stamp


def _stamped(cmds):
    """``{node: (publish_version_id, number)}`` as the Maya handler reads them back."""
    from tik_bridge.handlers.maya import MayaHandler

    return {node: (pv, n) for pv, n, node in MayaHandler().iter_input_stamps()}


def _stamped_nodes(cmds):
    nodes = [node for node, stamp in _stamped(cmds).items() if stamp == (PV, NUMBER)]
    assert nodes, "no input stamp in the scene"
    return nodes


def _meshes_under(cmds, node):
    return cmds.listRelatives(node, allDescendents=True, type="mesh", fullPath=True) or []


def _assert_imported(cmds, namespace=None):
    nodes = _stamped_nodes(cmds)
    for node in nodes:
        assert cmds.nodeType(node) == "transform"
        assert not cmds.listRelatives(node, parent=True), "stamps go on top nodes"
    assert any(_meshes_under(cmds, n) for n in nodes)
    if namespace is not None:
        assert all(n.lstrip("|").startswith(namespace + ":") for n in nodes), nodes
    return nodes


def _assert_referenced(cmds, file_name):
    (node,) = _stamped_nodes(cmds)
    assert cmds.nodeType(node) == "reference"
    assert cmds.referenceQuery(node, filename=True, withoutCopyNumber=True).endswith(file_name)
    namespace = cmds.referenceQuery(node, namespace=True)
    assert cmds.ls(namespace.lstrip(":") + ":*", type="mesh"), "referenced nodes arrived"
    return node


# -- source ------------------------------------------------------------------------------


@pytest.mark.parametrize(("ext", "file_type"), [(".ma", "mayaAscii"), (".mb", "mayaBinary")])
def test_source_import(cmds, registry, context, tmp_path, ext, file_type):
    path = _export(cmds, tmp_path / ("box" + ext), file_type)
    with _kept_selection(cmds):
        _ingest(registry, context, "source", path, "source")
    _assert_imported(cmds, namespace="box")
    assert cmds.namespaceInfo(currentNamespace=True) == ":"


def test_source_import_twice_gets_two_namespaces(cmds, registry, context, tmp_path):
    path = _export(cmds, tmp_path / "box.ma", "mayaAscii")
    _ingest(registry, context, "source", path, "source")
    _ingest(registry, context, "source", path, "source")
    nodes = sorted(n.lstrip("|").split(":")[0] for n in _stamped_nodes(cmds))
    assert nodes == ["box", "box1"]


def test_source_reference(cmds, registry, context, tmp_path):
    path = _export(cmds, tmp_path / "box.ma", "mayaAscii")
    with _kept_selection(cmds):
        _ingest(registry, context, "source", path, "source", mode="reference", namespace="hero")
    node = _assert_referenced(cmds, "box.ma")
    assert cmds.referenceQuery(node, namespace=True) == ":hero"


# -- alembic -----------------------------------------------------------------------------------


def test_alembic_import(cmds, registry, context, tmp_path):
    _plugin_or_skip(cmds, "AbcExport")
    _plugin_or_skip(cmds, "AbcImport")
    path = _export(cmds, tmp_path / "box.abc", "abc")
    with _kept_selection(cmds):
        _ingest(registry, context, "alembic", path, "alembic", category="Model")
    _assert_imported(cmds)
    assert cmds.namespaceInfo(currentNamespace=True) == ":"


def test_alembic_import_animation_fits_the_timeline(cmds, registry, context, tmp_path):
    _plugin_or_skip(cmds, "AbcExport")
    _plugin_or_skip(cmds, "AbcImport")
    path = _export(cmds, tmp_path / "box.abc", "abc")
    cmds.playbackOptions(minTime=50, maxTime=60)
    _ingest(registry, context, "alembic", path, "alembic", category="Animation")
    _assert_imported(cmds)
    assert cmds.playbackOptions(query=True, minTime=True) == 1
    assert cmds.playbackOptions(query=True, maxTime=True) == 10


def test_alembic_reference_is_a_gpu_cache(cmds, registry, context, tmp_path):
    _plugin_or_skip(cmds, "AbcExport")
    _plugin_or_skip(cmds, "gpuCache")
    path = _export(cmds, tmp_path / "box.abc", "abc")
    with _kept_selection(cmds):
        _ingest(registry, context, "alembic", path, "alembic", mode="reference")
    (node,) = _stamped_nodes(cmds)
    assert cmds.nodeType(node) == "transform"
    (shape,) = cmds.listRelatives(node, shapes=True, fullPath=True)
    assert cmds.nodeType(shape) == "gpuCache"
    assert Path(cmds.getAttr(shape + ".cacheFileName")) == path
    assert node.lstrip("|").startswith("box:")


# -- fbx -----------------------------------------------------------------------------------


@pytest.mark.parametrize("category", ["Model", "Animation"])
def test_fbx_import(cmds, registry, context, tmp_path, category):
    _plugin_or_skip(cmds, "fbxmaya")
    path = _export(cmds, tmp_path / "box.fbx", "FBX export")
    with _kept_selection(cmds):
        _ingest(registry, context, "fbx", path, "fbx", category=category)
    _assert_imported(cmds)
    assert cmds.namespaceInfo(currentNamespace=True) == ":"


def test_fbx_reference(cmds, registry, context, tmp_path):
    _plugin_or_skip(cmds, "fbxmaya")
    path = _export(cmds, tmp_path / "box.fbx", "FBX export")
    with _kept_selection(cmds):
        _ingest(registry, context, "fbx", path, "fbx", mode="reference")
    _assert_referenced(cmds, "box.fbx")


# -- usd -----------------------------------------------------------------------------------


def test_usd_import(cmds, registry, context, tmp_path):
    _plugin_or_skip(cmds, "mayaUsdPlugin")
    path = _export(cmds, tmp_path / "box.usd", "usd")
    with _kept_selection(cmds):
        _ingest(registry, context, "usd", path, "usd", category="Model")
    _assert_imported(cmds)


def test_usd_reference(cmds, registry, context, tmp_path):
    _plugin_or_skip(cmds, "mayaUsdPlugin")
    path = _export(cmds, tmp_path / "box.usd", "usd")
    with _kept_selection(cmds):
        _ingest(registry, context, "usd", path, "usd", mode="reference")
    _assert_referenced(cmds, "box.usd")


# -- stl -----------------------------------------------------------------------------------


def test_stl_import(cmds, registry, context, tmp_path):
    _plugin_or_skip(cmds, "stlTranslator")
    path = _export(cmds, tmp_path / "box.stl", "STLExport")
    with _kept_selection(cmds):
        _ingest(registry, context, "stl", path, "stl")
    _assert_imported(cmds)


# -- image plane ----------------------------------------------------------------------------


def test_image_plane_still(cmds, registry, context, tmp_path):
    path = _png(tmp_path / "board.png")
    with _kept_selection(cmds):
        _ingest(registry, context, "image_plane", path, "image")
    (node,) = _stamped_nodes(cmds)
    (shape,) = cmds.listRelatives(node, shapes=True, fullPath=True)
    assert cmds.nodeType(shape) == "imagePlane"
    assert Path(cmds.getAttr(shape + ".imageName")) == path
    assert cmds.getAttr(shape + ".useFrameExtension") is False
    assert cmds.getAttr(shape + ".width") == pytest.approx(12.0)


def test_image_plane_sequence(cmds, registry, context, tmp_path):
    for frame in (1001, 1002, 1003):
        _png(tmp_path / f"plate.{frame:04d}.png")
    _ingest(
        registry, context, "image_plane", tmp_path / "plate.####.png", "render", sequential=True
    )
    (node,) = _stamped_nodes(cmds)
    (shape,) = cmds.listRelatives(node, shapes=True, fullPath=True)
    assert Path(cmds.getAttr(shape + ".imageName")) == tmp_path / "plate.1001.png"
    assert cmds.getAttr(shape + ".useFrameExtension") is True
    assert cmds.listConnections(shape + ".frameExtension")


# -- helpers -------------------------------------------------------------------------------


class _kept_selection:  # noqa: N801 - reads as a context manager
    """Select a locator, run the block, check the locator is still the selection."""

    def __init__(self, cmds):
        self.cmds = cmds

    def __enter__(self):
        self.locator = self.cmds.spaceLocator(name="keepMe")[0]
        self.cmds.select(self.locator, replace=True)
        return self.locator

    def __exit__(self, *exc):
        if exc[0] is None:
            assert self.cmds.ls(selection=True) == [self.locator]
        return False
