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
