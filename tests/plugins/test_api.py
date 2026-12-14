from __future__ import annotations

import ast
from pathlib import Path

import tik_manager5.plugins
from tik_manager5.plugins import (
    PLUGIN_API_VERSION,
    BaseDccHandler,
    DccHandler,
    ExtractedElement,
    Extractor,
    FilesystemTransport,
    FrameRanges,
    Ingestor,
    Transport,
    ValidationResult,
    ValidationState,
    Validator,
)

PACKAGE = Path(tik_manager5.plugins.__file__).parent


def test_api_version_is_one():
    assert PLUGIN_API_VERSION == 1
    assert Validator.api_version == 1


def test_names_and_labels_default_from_the_class():
    class MeshChecks(Validator):
        pass

    class Usd(Extractor):
        pass

    class Named(Extractor):
        name = "usd_layer"
        role = "usd"
        label = "USD layer"

    assert MeshChecks.name == "meshchecks" and MeshChecks.label == "MeshChecks"
    assert Usd.role == "usd"
    assert (Named.name, Named.role, Named.label) == ("usd_layer", "usd", "USD layer")
    assert Validator.is_abstract() and not MeshChecks.is_abstract()


def test_validation_result_helpers():
    ok = ValidationResult.ok()
    warn = ValidationResult.warning("Heads up", ["a"])
    failed = ValidationResult.failed("Broken", ("b", "c"))
    assert ok.passed and warn.passed and not failed.passed
    assert failed.items == ("b", "c")
    assert failed.to_dict() == {
        "plugin": "",
        "state": "failed",
        "message": "Broken",
        "items": ["b", "c"],
    }
    assert ValidationState("warning") is ValidationState.WARNING


def test_validator_must_return_a_result():
    class Sloppy(Validator):
        def check(self, context):
            return True

    result = Sloppy().run(None)
    assert result.state is ValidationState.FAILED
    assert "ValidationResult" in result.message
    assert result.plugin == "sloppy"


def test_extracted_element_unpacks_as_role_and_path(tmp_path):
    role, path = ExtractedElement("usd", tmp_path / "a.usd")
    assert role == "usd" and path.name == "a.usd"


def test_ingestor_accepts(tmp_path):
    class Abc(Ingestor):
        roles = ("cache",)
        extensions = (".ABC",)

    ing = Abc()
    assert ing.accepts("cache", tmp_path / "a.abc")
    assert not ing.accepts("cache", tmp_path / "a.fbx")
    # Roles rank, extensions gate: another role's .abc is still an Alembic (as TM4).
    assert ing.accepts("model", tmp_path / "a.abc")
    assert not ing.accepts("model", tmp_path / "a.fbx")
    assert not ing.accepts("cache", tmp_path / "a.abc", mode="reference")
    assert ing.accepts("cache", tmp_path)  # a bundle folder has no extension to check

    class Guides(Ingestor):
        roles = ("guides",)

    assert Guides().accepts("guides", tmp_path / "a.trg")
    assert not Guides().accepts("rig", tmp_path / "a.trg")  # roles alone stay strict


def test_protocols_and_defaults(tmp_path):
    handler = BaseDccHandler()
    assert isinstance(handler, DccHandler)
    assert handler.get_scene_file() is None and not handler.is_modified()
    # The plugin protocol extends the engine's: one handler serves both.
    from tik_manager5.core.dcc import SceneHandler

    assert SceneHandler in DccHandler.__mro__ and isinstance(handler, SceneHandler)
    assert handler.version() == "" and handler.read_input_stamps() == []
    assert handler.thumbnail(tmp_path / "t.jpg", 4, 4) is None
    transport = FilesystemTransport()
    assert isinstance(transport, Transport)
    assert transport.ensure_local(tmp_path) == tmp_path
    assert not transport.is_locked(tmp_path)
    ranges = FrameRanges.from_list([1, 1001, 1100, 1200])
    assert ranges.to_list() == [1, 1001, 1100, 1200]


def test_package_keeps_python_39_syntax():
    for path in PACKAGE.glob("*.py"):
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path), feature_version=(3, 9))


def test_package_imports_no_dcc_or_qt():
    banned = {"maya", "hou", "nuke", "bpy", "PySide2", "PySide6", "PyQt5", "tik_manager4"}
    for path in PACKAGE.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots = {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                roots = {node.module.split(".")[0]}
            else:
                continue
            assert not roots & banned, f"{path.name} imports {roots & banned}"
