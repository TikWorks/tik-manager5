"""plugins.list: the folders and plugins a publish in a DCC loads, and what did not load."""

from __future__ import annotations

from pathlib import Path


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


CHECK = """
from tik_manager5.plugins import Validator, ValidationResult

class Naming(Validator):
    name = "naming"
    dcc = "maya"

    def check(self, context):
        return ValidationResult.ok()
"""


def test_plugins_list_without_and_with_a_project(rpc, tmp_path, monkeypatch):
    monkeypatch.setenv("TIK_STUDIO", str(tmp_path / "commons"))
    _write(tmp_path / "commons" / "plugins" / "maya" / "naming.py", CHECK)
    _write(tmp_path / "show" / ".tik" / "plugins" / "broken.py", "1/0\n")

    got = rpc.call("plugins.list", {"dcc": "maya", "entry_points": False})
    assert [f["scope"] for f in got["folders"]] == ["studio", "user"]
    assert [(p["name"], p["scope"]) for p in got["plugins"]] == [("naming", "studio")]
    assert got["errors"] == []

    handle = rpc.call("project.open", {"project_root": str(tmp_path / "show")})["handle"]
    got = rpc.call("plugins.list", {"handle": handle, "dcc": "maya", "entry_points": False})
    assert [f["scope"] for f in got["folders"]] == ["studio", "project", "user"]
    assert got["folders"][1]["exists"]
    (error,) = got["errors"]
    assert error["source"].endswith("broken.py")
    assert "ZeroDivisionError" in error["message"] and "Traceback" in error["traceback"]
    assert rpc.call("plugins.list", {"dcc": "houdini", "entry_points": False})["plugins"] == []


def test_the_catalog_names_every_plugin_and_its_dccs(rpc, tmp_path, monkeypatch):
    monkeypatch.setenv("TIK_STUDIO", str(tmp_path / "commons"))
    _write(tmp_path / "commons" / "plugins" / "maya" / "naming.py", CHECK)
    got = rpc.call("plugins.catalog", {"dccs": ["maya", "houdini"], "entry_points": False})
    assert got["dccs"] == ["maya", "houdini"]
    plugins = {(p["kind"], p["name"]): p for p in got["plugins"]}
    naming = plugins[("validator", "naming")]
    assert (naming["scope"], naming["dccs"]) == ("studio", ["maya"])
    # Tik Manager's own Maya plugins are listed outside Maya, with their settings.
    ngons = plugins[("validator", "ngons")]
    assert (ngons["scope"], ngons["dccs"], ngons["label"]) == ("builtin", ["maya"], "N-gons")
    assert ngons["description"].startswith("N-gons: faces with more than four sides.")
    forbidden = plugins[("validator", "forbidden_nodes")]["settings"]["node_types"]
    assert forbidden["type"] == "list" and "unknown" in forbidden["default"]
    alembic = plugins[("extractor", "alembic")]
    assert alembic["extensions"] == [".abc"] and alembic["settings"]
    # Houdini's own plugins too (TM5-46); a name both DCCs have says what each writes.
    source = plugins[("extractor", "source")]
    assert source["dccs"] == ["maya", "houdini"]
    assert source["dcc_extensions"] == {
        "maya": [".mb"],
        "houdini": [".hip", ".hiplc", ".hipnc"],
    }
    assert plugins[("validator", "missing_files")]["dccs"] == ["houdini"]
    assert not any(p["kind"] == "ingestor" for p in got["plugins"])


PACKAGE_CHECK = """
from tik_manager5.plugins import Extractor, ValidationResult, Validator

class UsdOpens(Validator):
    name = "usd_opens"
    dcc = "maya"
    target = "package"
    enabled_by_default = False
    requires = ("usd",)

    def check(self, context):
        return ValidationResult.ok()

class UsdLayer(Extractor):
    name = "usd_layer"
    dcc = "maya"
    role = "usd"

    def extract(self, output_dir, context):
        return []
"""

HOOKS = """
from tik_manager5.plugins import Hook

class Gate(Hook):
    name = "gate"
    label = "Zebra gate"
    records = ("publish_version",)

    def pre(self, event):
        pass

class LastLook(Hook):
    name = "last_look"
    label = "Last look"
    actions = ("publish",)
    stage = "after_extract"

    def pre(self, event):
        pass

class Notify(Hook):
    name = "notify"
    label = "Notify"
    records = ("publish_version",)

    def post(self, event):
        return None

class SaveGate(Hook):
    name = "save_gate"
    label = "Save gate"
    records = ("work_version",)

    def pre(self, event):
        pass
"""

CATALOG_KEYS = {
    "kind",
    "name",
    "label",
    "description",
    "scope",
    "ignorable",
    "optional",
    "extensions",
    "settings",
    "dccs",
    "dcc_extensions",
}


def _project_catalog(rpc, tmp_path, plugin: str, **params) -> dict:
    """``plugins.catalog`` for Maya, of a project whose plugin folder holds ``plugin``."""
    _write(tmp_path / "show" / ".tik" / "plugins" / "studio_plugins.py", plugin)
    handle = rpc.call("project.open", {"project_root": str(tmp_path / "show")})["handle"]
    got = rpc.call(
        "plugins.catalog",
        {"handle": handle, "dccs": ["maya"], "entry_points": False, **params},
    )
    assert not [e for e in got["errors"] if e["source"].endswith("studio_plugins.py")]
    return got


def test_catalog_entries_carry_target_default_and_roles(rpc, tmp_path):
    got = _project_catalog(rpc, tmp_path, PACKAGE_CHECK)
    plugins = {(p["kind"], p["name"]): p for p in got["plugins"]}
    check = plugins[("validator", "usd_opens")]
    assert check["target"] == "package"
    assert check["enabled_by_default"] is False
    assert check["requires"] == ["usd"]
    assert check["produces"] == []
    layer = plugins[("extractor", "usd_layer")]
    assert layer["target"] == ""
    assert layer["enabled_by_default"] is True  # an extractor has none
    assert layer["requires"] == []
    assert layer["produces"] == ["usd"]
    assert plugins[("validator", "ngons")]["target"] == "scene"


def test_catalog_without_actions_lists_no_hooks(rpc, tmp_path):
    got = _project_catalog(rpc, tmp_path, HOOKS)
    assert set(got) == {"dccs", "plugins", "errors"}
    assert {p["kind"] for p in got["plugins"]} == {"validator", "extractor"}
    assert all(set(p) >= CATALOG_KEYS for p in got["plugins"])


def test_catalog_with_actions_lists_hooks(rpc, tmp_path):
    without = _project_catalog(rpc, tmp_path, HOOKS)["plugins"]
    got = _project_catalog(rpc, tmp_path, HOOKS, actions=True)["plugins"]
    # The validators and extractors as before, then the hooks by label.
    assert got[: len(without)] == without
    actions = got[len(without) :]
    assert [(p["kind"], p["name"], p["stage"], p["automatic"]) for p in actions] == [
        ("action", "last_look", "after_extract", True),
        ("action", "notify", "before_extract", False),  # no pre
        ("action", "save_gate", "before_extract", False),  # not about publishes
        ("action", "gate", "before_extract", True),
    ]
    assert all(set(p) >= CATALOG_KEYS for p in actions)
    assert (actions[0]["target"], actions[0]["produces"]) == ("", [])


def test_the_overview_and_a_new_plugin_for_the_hub(rpc, tmp_path, monkeypatch):
    """TM5-110: the hub's Plugins view and its New Plugin button."""
    monkeypatch.setenv("TIK_STUDIO", str(tmp_path / "commons"))
    _write(tmp_path / "commons" / "plugins" / "maya" / "naming.py", CHECK)
    _write(tmp_path / "show" / ".tik" / "plugins" / "broken.py", "1/0\n")
    handle = rpc.call("project.open", {"project_root": str(tmp_path / "show")})["handle"]

    made = rpc.call(
        "plugins.new",
        {"handle": handle, "kind": "hook", "name": "notify", "scope": "project"},
    )
    assert made["path"] == str(tmp_path / "show" / ".tik" / "plugins" / "notify.py")
    got = rpc.call("plugins.overview", {"handle": handle, "dccs": ["maya"], "entry_points": False})
    rows = {(p["kind"], p["name"]): p for p in got["plugins"] if p["scope"] != "builtin"}
    assert rows[("validator", "naming")]["scope"] == "studio"
    assert rows[("hook", "notify")]["scope"] == "project"
    assert any(e["source"].endswith("broken.py") and e["scope"] == "project" for e in got["errors"])

    import json

    params = {"kind": "hook", "name": "notify", "scope": "project", "handle": handle}
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "plugins.new", "params": params})
    error = json.loads(rpc.handle_bytes(body.encode()))["error"]
    assert error["code"] == -32602 and "exists" in error["message"]


CATALOG_OUTSIDE_A_DCC = """
import json, sys
from tik_manager5.sidecar.plugins import _plugins_catalog
got = _plugins_catalog(None, {"handle": None, "dccs": None, "entry_points": False})
print(json.dumps(got))
"""


def test_the_catalog_in_the_standalone_hub_lists_every_dcc(tmp_path):
    """The standalone hub's sidecar has only the engine on sys.path: Tik Manager's own
    plugins still load, and every DCC that ships plugins is listed (ZBrush too)."""
    import json
    import os
    import subprocess
    import sys

    src = Path(__file__).resolve().parents[2] / "src"
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "TIK_BRIDGE_PATH")}
    env["PYTHONPATH"] = str(src)
    env["TIK_USER_SETTINGS"] = str(tmp_path / "settings.json")
    env.pop("TIK_STUDIO", None)
    out = subprocess.run(
        [sys.executable, "-c", CATALOG_OUTSIDE_A_DCC],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    got = json.loads(out)
    assert got["errors"] == []
    assert got["dccs"][:5] == ["maya", "3dsmax", "houdini", "blender", "nuke"]
    assert "zbrush" in got["dccs"] and "cinema4d" in got["dccs"]
    plugins = {(p["kind"], p["name"]): p for p in got["plugins"]}
    assert "zbrush" in plugins[("extractor", "alembic")]["dccs"]
    assert plugins[("extractor", "obj")]["dccs"] == ["zbrush"]
    assert "maya" in plugins[("validator", "ngons")]["dccs"]
