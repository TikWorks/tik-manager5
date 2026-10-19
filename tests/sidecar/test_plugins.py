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
