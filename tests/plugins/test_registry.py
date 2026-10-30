from __future__ import annotations

import hashlib
from importlib import metadata
from pathlib import Path

import pytest

from tik_manager5.plugins import PluginRegistry, Validator

GOOD = """
from tik_manager5.plugins import Extractor, ValidationResult, Validator

class Clean(Validator):
    dcc = "maya"
    version = "2.1"
    label = "Clean scene"

    def check(self, context):
        return ValidationResult.ok()

class Abc(Extractor):
    dcc = "maya"
    role = "alembic"

    def extract(self, output_dir, context):
        return []

class _Helper:  # not a plugin, ignored
    pass
"""

ANY_DCC = """
from tik_manager5.plugins import ValidationResult, Validator

class Naming(Validator):
    def check(self, context):
        return ValidationResult.ok()
"""


def test_discovers_plugins_from_a_directory(tmp_path, write_plugin):
    good = write_plugin("studio_checks.py", GOOD)
    write_plugin("naming.py", ANY_DCC)
    write_plugin("_private.py", "raise RuntimeError('underscore files are skipped')")
    (tmp_path / "plugins" / "notes.txt").write_text("not python")

    reg = PluginRegistry()
    loaded = reg.load_directory(tmp_path / "plugins")
    assert reg.errors == []
    assert [(i.kind, i.name) for i in loaded] == [
        ("validator", "naming"),
        ("validator", "clean"),
        ("extractor", "abc"),
    ]
    clean = reg.get("validator", "clean", "maya")
    assert clean.dcc == "maya"
    assert clean.version == "2.1"
    assert clean.label == "Clean scene"
    assert clean.origin == "file"
    assert clean.source == str(good.resolve())
    assert clean.sha256 == hashlib.sha256(good.read_bytes()).hexdigest()
    assert clean.plugin().check(None).passed


def test_filters_by_kind_and_dcc(tmp_path, write_plugin):
    write_plugin("studio_checks.py", GOOD)
    write_plugin("naming.py", ANY_DCC)
    reg = PluginRegistry()
    reg.load_directory(tmp_path / "plugins")
    assert {i.name for i in reg.plugins("validator", "maya")} == {"clean", "naming"}
    assert {i.name for i in reg.plugins("validator", "houdini")} == {"naming"}
    assert {i.name for i in reg.plugins("extractor")} == {"abc"}
    with pytest.raises(KeyError):
        reg.get("validator", "clean", "houdini")


def test_broken_plugin_is_isolated(tmp_path, write_plugin):
    write_plugin("a_syntax.py", "def broken(:\n")
    write_plugin("b_import.py", "import module_that_does_not_exist\n")
    write_plugin("c_good.py", ANY_DCC)
    write_plugin(
        "d_bad_decl.py",
        """
        from tik_manager5.plugins import ValidationResult, Validator

        class FromTheFuture(Validator):
            api_version = 99

            def check(self, context):
                return ValidationResult.ok()
        """,
    )
    reg = PluginRegistry()
    reg.load_directory(tmp_path / "plugins")
    assert [i.name for i in reg.plugins()] == ["naming"]
    assert len(reg.errors) == 3
    by_file = {Path(e.source.split("::")[0]).name: e for e in reg.errors}
    assert "SyntaxError" in by_file["a_syntax.py"].message
    assert "ModuleNotFoundError" in by_file["b_import.py"].message
    assert "Traceback" in by_file["b_import.py"].traceback
    assert "plugin API v99" in by_file["d_bad_decl.py"].message


def test_missing_directory_is_an_error_not_a_crash(tmp_path):
    reg = PluginRegistry()
    assert reg.load_directory(tmp_path / "nope") == []
    assert reg.errors[0].message == "plugin directory does not exist"


def test_later_source_shadows_earlier(tmp_path, write_plugin):
    site = tmp_path / "site"
    studio = tmp_path / "studio"
    write_plugin("naming.py", ANY_DCC, folder=site)
    write_plugin("naming.py", ANY_DCC.replace("ok()", "warning('studio rule')"), folder=studio)
    reg = PluginRegistry()
    reg.load_directory(site)
    reg.load_directory(studio)
    (info,) = reg.plugins()
    assert info.source.startswith(str(studio.resolve()))
    assert len(reg.shadowed) == 1
    assert info.plugin().check(None).message == "studio rule"


def _dist(tmp_path, entry_points: str):
    dist = tmp_path / "site-packages" / "studio_tools-1.0.dist-info"
    dist.mkdir(parents=True)
    (dist / "METADATA").write_text("Metadata-Version: 2.1\nName: studio-tools\nVersion: 1.0\n")
    (dist / "entry_points.txt").write_text(entry_points)
    return dist.parent


def test_discovers_plugins_via_entry_points(tmp_path, monkeypatch):
    site = _dist(
        tmp_path,
        "[tik_manager5.plugins]\n"
        "module = studio_ep_plugins\n"
        "single = studio_ep_plugins:Clean\n"
        "factory = studio_ep_plugins:make\n"
        "broken = studio_ep_missing:Nope\n",
    )
    (site / "studio_ep_plugins.py").write_text(
        GOOD
        + """
class Built(Validator):
    def check(self, context):
        return ValidationResult.ok()

def make():
    return [Built]
"""
    )
    monkeypatch.syspath_prepend(str(site))
    found = metadata.entry_points()
    group = (
        found.select(group="tik_manager5.plugins")  # Python 3.10+
        if hasattr(found, "select")
        else found.get("tik_manager5.plugins", ())
    )
    assert any(ep.name == "factory" for ep in group)

    reg = PluginRegistry()
    reg.load_entry_points()
    names = {(i.kind, i.name) for i in reg.plugins()}
    assert names == {("validator", "clean"), ("extractor", "abc"), ("validator", "built")}
    clean = reg.get("validator", "clean")
    assert clean.origin == "entry_point"
    assert clean.sha256 == hashlib.sha256((site / "studio_ep_plugins.py").read_bytes()).hexdigest()
    (error,) = reg.errors
    assert error.origin == "entry_point" and error.source.startswith("broken")


def test_entry_points_can_be_injected():
    class Local(Validator):
        def check(self, context):
            raise NotImplementedError

    ep = metadata.EntryPoint(name="x", value="tests.plugins.test_registry:_ep_target", group="g")
    globals()["_ep_target"] = Local
    reg = PluginRegistry()
    reg.load_entry_points(entry_points=[ep])
    assert reg.get("validator", "local").origin == "entry_point"


def test_register_rejects_non_plugins():
    reg = PluginRegistry()
    with pytest.raises(ValueError):
        reg.register(object)
    with pytest.raises(ValueError):
        reg.register(Validator)


def test_plugin_info_to_dict_is_json_ready(tmp_path, write_plugin):
    write_plugin("naming.py", ANY_DCC)
    reg = PluginRegistry()
    reg.load_directory(tmp_path / "plugins")
    (info,) = reg.plugins()
    entry = info.to_dict()
    assert set(entry) == {
        "name",
        "kind",
        "dcc",
        "version",
        "api_version",
        "origin",
        "source",
        "sha256",
        "scope",
    }
    assert entry["api_version"] == 1


def test_a_file_is_hashed_once_however_many_plugins_it_holds(tmp_path, write_plugin, monkeypatch):
    from tik_manager5.plugins import registry as registry_module

    good = write_plugin("studio_checks.py", GOOD)
    calls = []
    real = registry_module._sha256
    monkeypatch.setattr(registry_module, "_sha256", lambda p: calls.append(p) or real(p))
    sha = hashlib.sha256(good.read_bytes()).hexdigest()

    reg = PluginRegistry()
    loaded = reg.load_directory(tmp_path / "plugins")
    assert len(loaded) == 2 and len(calls) == 1
    assert {i.sha256 for i in loaded} == {sha}

    calls.clear()
    reg = PluginRegistry()
    loaded = reg.load_directory(tmp_path / "plugins", approved={sha})
    assert len(loaded) == 2 and calls == []  # the approval check's hash is reused
    assert {i.sha256 for i in loaded} == {sha}

    # The memo lasts one load: a changed file records its new hash.
    good.write_text(GOOD + "\n# edited\n")
    loaded = reg.load_file(good)
    assert {i.sha256 for i in loaded} == {hashlib.sha256(good.read_bytes()).hexdigest()}
