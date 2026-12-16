"""Tools outside Tik Manager declare themselves (``dccs.load_tools``), so Tik Manager
names no tool it does not ship."""

import json

from tik_manager5.core import dccs


def test_a_tool_file_registers_the_tool_and_its_document_kind(tmp_path, monkeypatch):
    folder = tmp_path / "tools"
    folder.mkdir()
    (folder / "drawer.tiktool.json").write_text(
        json.dumps(
            {"id": "drawer", "name": "Drawer", "extensions": [".drw"], "document_kind": "drawing"}
        ),
        encoding="utf-8",
    )
    (folder / "broken.tiktool.json").write_text("{not json", encoding="utf-8")
    monkeypatch.setenv(dccs.TOOL_PATH, str(folder))

    found = dccs.spec_for("drawer")
    assert found is not None and found.display == "Drawer" and found.extensions == (".drw",)
    assert dccs.display_name("drawer") == "Drawer"
    assert dccs.document_kinds()["drawing"] == "drawer"
    assert found in dccs.tool_specs()
    assert "drawer" not in dccs.dcc_ids()  # a tool, never an application
    assert dccs.spec_for_file("scene.drw") is None  # and it claims no extension


def test_a_built_in_tool_is_never_replaced(monkeypatch):
    built_in = dccs.spec_for("face_designer")
    assert dccs.register_tool(dccs.DccSpec("face_designer", "Other", (".x",))) is built_in
    assert dccs.spec_for("face_designer") is built_in
