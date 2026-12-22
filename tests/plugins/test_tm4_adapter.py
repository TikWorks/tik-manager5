"""Acceptance: unmodified TM4 Maya plugins run through TM5's registry and runner."""

from __future__ import annotations

import hashlib
import sys

import pytest

from tik_manager5.plugins import (
    IngestRequest,
    PluginFailure,
    PluginRegistry,
    PublishRunner,
    ValidationState,
    run_ingest,
    tm4_adapter,
)

from .conftest import FIXTURES

MAYA = FIXTURES / "maya"
PUBLISH_VERSION_ID = "0192f0c1-7a5e-7c2b-9d3e-4f5a6b7c8d9e"


@pytest.fixture
def registry(tm4_compat):
    reg = PluginRegistry()
    for folder in ("validate", "extract", "ingest"):
        reg.load_directory(MAYA / folder, tm4_dcc="maya")
    assert reg.errors == []
    return reg


def test_tm4_plugins_are_discovered_with_provenance(registry):
    names = {(i.kind, i.name) for i in registry.plugins(dcc="maya")}
    assert names == {
        ("validator", "ngons"),
        ("validator", "fps"),
        ("extractor", "alembic"),
        ("extractor", "stl"),
        ("ingestor", "alembic"),
    }
    info = registry.get("validator", "ngons", "maya")
    assert info.label == "Ngons"
    assert info.dcc == "maya" and info.version == "tm4"
    assert info.origin == "file" and info.source.endswith("ngons.py")
    assert info.sha256 == hashlib.sha256((MAYA / "validate" / "ngons.py").read_bytes()).hexdigest()
    # Not in the runtime for anything but maya.
    assert registry.plugins("validator", dcc="houdini") == []


def test_tm4_modules_import_without_tik_manager4(registry):
    stand_in = sys.modules["tik_manager4.dcc.validate_core"]
    assert stand_in.ValidateCore.__module__ == "tik_manager5.plugins._tm4_compat"
    assert tm4_adapter.tm4_kind(registry.get("validator", "fps").plugin.tm4_class) == "validator"


def test_ngons_validator_fails_then_selects(registry, tm4_compat):
    tm4_compat.meshes = {"cubeShape": 0, "sphereShape": 3}
    runner = PublishRunner(registry, "maya")
    report = runner.validate(validators=["ngons"])
    (result,) = report.results
    assert result.state is ValidationState.FAILED
    assert "sphereShape" in result.message and "cubeShape" not in result.message
    assert result.plugin == "ngons"
    assert result.ignorable and not report.passed
    assert result.fix is None  # Ngons.autofixable is False
    assert result.select is not None
    result.select()
    assert tm4_compat.selection == ["sphereShape"]
    # The artist may ignore it, as in the TM4 publish dialog.
    assert runner.validate(validators=["ngons"], ignore={"ngons"}).passed


def test_ngons_validator_passes_on_clean_scene(registry, tm4_compat):
    tm4_compat.meshes = {"cubeShape": 0}
    report = PublishRunner(registry, "maya").validate(validators=["ngons"])
    assert report.results[0].state is ValidationState.OK
    assert report.passed


def test_fps_validator_reads_metadata_and_fixes(registry, tm4_compat):
    tm4_compat.fps = 24.0
    runner = PublishRunner(registry, "maya")
    ctx = runner.context(metadata={"fps": 25.0})
    (result,) = runner.validate(ctx, validators=["fps"]).results
    assert result.state is ValidationState.FAILED
    assert "Expected: 25.0" in result.message and "Found: 24.0" in result.message
    assert result.fix is not None
    fixed = result.fix()
    assert tm4_compat.fps == 25.0
    assert fixed.state is ValidationState.OK
    assert fixed.fix is None


def test_alembic_extractor_runs_unchanged(registry, tm4_compat, tmp_path):
    runner = PublishRunner(registry, "maya")
    out = tmp_path / "publish" / "v003"
    ctx = runner.context(category="Animation", name="charA", publish_version=3)
    result = runner.run(out, ctx, validators=[], extractors=["alembic"])
    assert result.ok, result.extractions
    ((role, path),) = result.elements
    assert role == "alembic"
    assert path == out / "ALEMBIC_charA_v003.abc"
    assert path.is_file()
    # Category function picked from context.category, frame range from the scene.
    command = path.read_text()
    assert "-frameRange 1001.0 1100.0" in command
    assert "-step 1.0" in command


def test_alembic_settings_come_from_tm4_ui_and_studio_override(registry, tm4_compat, tmp_path):
    extractor = registry.get("extractor", "alembic", "maya").plugin()
    assert extractor.default_settings()["Animation"]["sub_steps"] == 1
    assert extractor.settings_schema()["Animation"]["start_frame"].label == "Start Frame"
    assert extractor.extensions == (".abc",)

    runner = PublishRunner(
        registry,
        "maya",
        studio_settings={"alembic": {"Animation": {"sub_steps": 2, "start_frame": 990}}},
    )
    ctx = runner.context(category="Animation", name="charA", publish_version=1)
    result = runner.run(tmp_path, ctx, validators=[], extractors=["alembic"])
    command = result.elements[0][1].read_text()
    assert "-frameRange 990 1100.0 -step 0.5" in command


def test_tm4_metadata_overrides_extractor_settings(registry, tm4_compat, tmp_path):
    runner = PublishRunner(registry, "maya")
    ctx = runner.context(
        category="Layout", name="shot", publish_version=2, metadata={"end_frame": 1050}
    )
    result = runner.run(tmp_path, ctx, validators=[], extractors=["alembic"])
    assert "-frameRange 1001.0 1050" in result.elements[0][1].read_text()


def test_bundled_stl_extractor_returns_its_folder(registry, tm4_compat, tmp_path):
    tm4_compat.meshes = {"cubeShape": 0, "coneShape": 0}
    runner = PublishRunner(registry, "maya")
    ctx = runner.context(category="Model", name="prop", publish_version=1)
    result = runner.run(tmp_path, ctx, validators=[], extractors=["stl"])
    assert result.ok
    (element,) = result.extractions[0].elements
    assert element.role == "stl"
    assert element.path.is_dir() and element.path.name == "STL_prop_v001"
    assert sorted(p.name for p in element.path.iterdir()) == ["cone.stl", "cube.stl"]
    assert element.meta["bundled"] is True
    assert set(element.meta["bundle_info"]) == {"cube", "cone"}


def test_tm4_extract_failure_is_reported_not_raised(registry, tm4_compat, tmp_path):
    tm4_compat.meshes = {}  # the STL extractor raises "No polygon mesh object found"
    runner = PublishRunner(registry, "maya")
    result = runner.run(tmp_path, runner.context(name="x"), validators=[], extractors=["stl"])
    (outcome,) = result.extractions
    assert outcome.state == "failed"
    assert "No polygon mesh object found" in outcome.detail
    assert not result.ok


def test_full_tm4_publish_validate_then_extract(registry, tm4_compat, tmp_path):
    tm4_compat.meshes = {"cubeShape": 0}
    runner = PublishRunner(registry, "maya")
    ctx = runner.context(category="Model", name="prop", publish_version=4, metadata={"fps": 25.0})
    result = runner.run(tmp_path, ctx, validators=["ngons", "fps"], extractors=["alembic", "stl"])
    assert [r.plugin for r in result.report.results] == ["ngons", "fps"]
    assert result.ok
    assert [role for role, _ in result.elements] == ["alembic", "stl"]


def test_tm4_ingestor_returns_input_stamp(registry, tm4_compat, tmp_path):
    abc = tmp_path / "ALEMBIC_charA_v003.abc"
    abc.write_text("abc")
    ingestor = registry.get("ingestor", "alembic", "maya").plugin()
    assert ingestor.modes == ("import", "reference")
    assert not ingestor.accepts("alembic", tmp_path / "x.fbx")

    request = IngestRequest(PUBLISH_VERSION_ID, 3, "alembic", abc)
    ctx = PublishRunner(registry, "maya").context(category="Animation")
    stamp = run_ingest(ingestor, request, ctx)
    assert stamp.to_dict() == {"publish_version_id": PUBLISH_VERSION_ID, "number": 3}
    name, (path, kwargs) = tm4_compat.calls[-1]
    assert name == "AbcImport" and path == str(abc)
    assert kwargs["fitTimeRange"] is True  # the Animation category function ran


def test_tm4_ingestor_failure_raises_plugin_failure(registry, tm4_compat, tmp_path):
    ingestor = registry.get("ingestor", "alembic", "maya").plugin()
    with pytest.raises(PluginFailure):
        run_ingest(
            ingestor, IngestRequest(PUBLISH_VERSION_ID, 1, "alembic", tmp_path / "missing.abc")
        )


def test_compat_modules_step_aside_for_real_tik_manager4(monkeypatch):
    tm4_adapter.remove_compat_modules()  # what another test's plugins left in this process
    real = type(sys)("tik_manager4")
    monkeypatch.setitem(sys.modules, "tik_manager4", real)
    assert tm4_adapter.install_compat_modules() == []
    assert "tik_manager4.dcc.extract_core" not in sys.modules


def test_adapt_rejects_non_tm4_classes():
    with pytest.raises(TypeError):
        tm4_adapter.adapt(object)
