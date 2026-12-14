"""Save New Work for a file the DCC writes itself (Trigger's data): ``tik-hub --new-work``
shows only the quick Save New Work, starting at the given category, and prints where and
what name; it writes nothing and never makes a category."""

from __future__ import annotations

import json

import pytest

from tik_manager5_hub import app, data_work
from tik_manager5_hub.views.picker_dialog import NODE_ROLE
from tik_manager5_hub.views.quick_save import QuickSaveDialog


@pytest.fixture
def api(project):
    from tik_manager5_hub.api import local_api

    found = local_api()
    found.hello()
    found.open_project(str(project[0]))
    yield found
    found.close_project()


def _answering(monkeypatch, seen, **typed):
    """Make the dialog's exec look at the dialog, type ``typed`` and press Save."""

    def exec_(dialog):
        dialog.recheck()
        current = dialog.tree.currentItem()
        seen.append(
            {
                "at": current.data(0, NODE_ROLE)["id"] if current is not None else "",
                "name": dialog.value("name"),
                "plan": dialog.plan_text.text(),
                "style": dialog.parentWidget().styleSheet() if dialog.parentWidget() else "",
            }
        )
        for key, value in typed.items():
            if key == "category":
                dialog.tree.setCurrentItem(dialog._items[value])
            elif key == "notes":
                dialog.fields["notes"].setPlainText(value)
            else:
                dialog.fields[key].setText(value)
        dialog._on_ok()
        return dialog.result()

    monkeypatch.setattr(QuickSaveDialog, "exec", exec_)


def test_it_starts_at_the_category_and_suggests_the_name(qtbot, api, project, monkeypatch):
    _root, info = project
    nodes = api.call("project.tree")["nodes"]
    before = sorted(n["id"] for n in nodes if n["kind"] == "category")
    seen = []
    _answering(monkeypatch, seen, notes="the body's weights")
    chosen = data_work.ask(api, "trigger3", info["anim_category_id"], "weights")
    assert chosen == {
        "root": api.project_root,
        "category_id": info["anim_category_id"],
        "name": "weights",
        "notes": "the body's weights",
    }
    (shown,) = seen
    assert shown["at"] == info["anim_category_id"] and shown["name"] == "weights"
    assert "of a new work" in shown["plan"] and "weights" in shown["plan"]
    after = api.call("project.tree")["nodes"]
    assert sorted(n["id"] for n in after if n["kind"] == "category") == before  # none made
    assert not [n for n in after if n["kind"] == "work" and "weights" in str(n.get("label"))]


def test_the_artist_can_save_it_somewhere_else(qtbot, api, project, monkeypatch):
    _root, info = project
    seen = []
    _answering(monkeypatch, seen, category=info["hero_model_category_id"], name="face")
    chosen = data_work.ask(api, "trigger3", info["anim_category_id"], "weights")
    assert chosen["category_id"] == info["hero_model_category_id"]
    assert chosen["name"] == "face"
    monkeypatch.setattr(QuickSaveDialog, "exec", lambda dialog: 0)
    assert data_work.ask(api, "trigger3", info["anim_category_id"]) is None  # cancelled


def test_app_new_work_prints_the_choice(qtbot, project, settings, monkeypatch, capsys):
    root, info = project
    _answering(monkeypatch, [])
    assert app.new_work(str(root), "trigger3", info["anim_category_id"], "body", settings) == 0
    printed = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert printed["category_id"] == info["anim_category_id"] and printed["name"] == "body"
    monkeypatch.setattr(QuickSaveDialog, "exec", lambda dialog: 0)
    assert app.new_work(str(root), "trigger3", info["anim_category_id"], "", settings) == 1
    assert capsys.readouterr().out == ""
    assert app.new_work(None, "trigger3", "", "", settings) == 1  # no project
    args = app.parse_args(["--new-work", "trigger3", "--category", "c", "--name", "n", "/p"])
    assert (args.new_work, args.category, args.name, args.project) == ("trigger3", "c", "n", "/p")


def test_in_a_dcc_the_dialogs_open_in_its_own_process(qtbot, project, monkeypatch):
    from tik_bridge import picker
    from tik_manager5_hub import in_dcc
    from tik_manager5_hub.views.picker_dialog import PickerDialog

    root, info = project
    monkeypatch.delenv("TIK_HUB_COMMAND", raising=False)
    monkeypatch.delenv("TIK_HUB_IN_PROCESS", raising=False)
    monkeypatch.setattr(in_dcc, "_APIS", {})
    assert picker.in_dcc() is in_dcc  # a Qt application is up and the hub is beside
    styled = []
    _answering(monkeypatch, styled)
    chosen = picker.ask_new_work(str(root), "trigger3", info["anim_category_id"], "body")
    assert chosen["category_id"] == info["anim_category_id"] and chosen["name"] == "body"
    assert styled[0]["style"]  # the quick Save New Work under the hub's look

    def choose(dialog):
        assert dialog.styleSheet() == "" and dialog.parentWidget().styleSheet()  # the hub's look
        dialog.select_work(info["anim_work_id"])
        dialog._use()
        return 1

    monkeypatch.setattr(PickerDialog, "exec", choose)
    found = picker.pick(str(root), "cache", [".abc"])
    assert found["path"].endswith("anim.abc")
    assert list(in_dcc._APIS) == [str(root)]  # one engine, kept for the next dialog
    # A scene not saved in a project yet: the hub's last project, still in this process.
    monkeypatch.setattr(in_dcc, "last_project", lambda: str(root))
    monkeypatch.setattr(picker, "_hub", lambda *args: pytest.fail("started tik-hub"))
    assert picker.pick(None, "cache", [".abc"])["path"].endswith("anim.abc")
    # No project at all: the artist is asked for one (never refused, never tik-hub).
    monkeypatch.setattr(in_dcc, "last_project", lambda: None)
    asked = []
    monkeypatch.setattr(in_dcc, "choose_project", lambda parent=None: asked.append(1) or None)
    assert picker.pick(None, "cache", [".abc"]) is None and asked == [1]  # cancelled
    monkeypatch.setattr(in_dcc, "choose_project", lambda parent=None: str(root))
    assert picker.pick(None, "cache", [".abc"])["path"].endswith("anim.abc")
    monkeypatch.setenv("TIK_HUB_IN_PROCESS", "0")
    assert picker.in_dcc() is None
