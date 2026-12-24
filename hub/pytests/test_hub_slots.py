"""The slots window: where several works of one tool go, set in one dialog (tikworks'
Auto Face spec, ``2026-12-24-face-rig-from-photo-design.md`` §6)."""

from __future__ import annotations

import pytest

from tik_manager5_hub.views.picker_dialog import NODE_ROLE
from tik_manager5_hub.views.slots_dialog import SlotsDialog

SLOTS = [
    {"key": "model", "label": "Model", "dcc": "maya", "file_format": ".mb"},
    {"key": "shapes", "label": "Shape Author", "dcc": "shape_author", "file_format": ".usdc"},
    {"key": "rig", "label": "Rig", "dcc": "trigger3", "file_format": ".tr"},
]


@pytest.fixture
def api(project):
    from tik_manager5_hub.api import local_api

    found = local_api()
    found.hello()
    found.open_project(str(project[0]))
    yield found
    found.close_project()


def _dialog(qtbot, api, slots=SLOTS, name="anna", tool="auto_face"):
    dialog = SlotsDialog(api, tool, slots, name)
    qtbot.addWidget(dialog)
    return dialog


def _categories(api):
    nodes = api.call("project.tree")["nodes"]
    return [node["id"] for node in nodes if node["kind"] == "category" and not node.get("deleted")]


def _pick(dialog, category_id):
    dialog.tree.setCurrentItem(dialog._items[category_id])


def test_a_row_per_slot_and_save_waits_for_every_place(qtbot, api):
    dialog = _dialog(qtbot, api)
    rows = [dialog.rows.topLevelItem(i) for i in range(dialog.rows.topLevelItemCount())]
    assert [row.text(0) for row in rows] == ["Model", "Shape Author", "Rig"]
    assert [row.text(1) for row in rows] == ["", "", ""]
    assert not dialog.ok_button.isEnabled()
    assert dialog.ok_button.toolTip() == "Pick where the Model goes."


def test_the_first_pick_fills_every_row_and_a_second_only_the_selected(qtbot, api):
    first, second = _categories(api)[:2]
    dialog = _dialog(qtbot, api)
    _pick(dialog, first)
    assert [dialog.place(slot["key"]) for slot in SLOTS] == [first, first, first]
    dialog.select("rig")
    _pick(dialog, second)
    assert [dialog.place(slot["key"]) for slot in SLOTS] == [first, first, second]
    # a row set by hand keeps its place when another row is picked for
    dialog.select("model")
    _pick(dialog, second)
    assert [dialog.place(slot["key"]) for slot in SLOTS] == [second, first, second]


def test_a_row_says_where_it_goes_and_what_is_saved(qtbot, api):
    first = _categories(api)[0]
    dialog = _dialog(qtbot, api)
    _pick(dialog, first)
    row = dialog.rows.topLevelItem(0)
    assert row.text(1) == dialog.label_of(first) and " / " in row.text(1)
    assert row.text(2).startswith("v001 of a new work")
    assert dialog.ok_button.isEnabled()


def test_a_name_is_needed(qtbot, api):
    dialog = _dialog(qtbot, api, name="")
    _pick(dialog, _categories(api)[0])
    assert not dialog.ok_button.isEnabled()
    dialog.name.setText("anna")
    assert dialog.ok_button.isEnabled()


def test_save_answers_with_the_places_and_makes_nothing(qtbot, api):
    first, second = _categories(api)[:2]
    before = api.call("project.tree")["nodes"]
    dialog = _dialog(qtbot, api)
    _pick(dialog, first)
    dialog.select("rig")
    _pick(dialog, second)
    dialog._on_ok()
    assert dialog.result_value == {
        "root": api.project_root,
        "name": "anna",
        "places": {
            "model": {"category_id": first, "label": dialog.label_of(first)},
            "shapes": {"category_id": first, "label": dialog.label_of(first)},
            "rig": {"category_id": second, "label": dialog.label_of(second)},
        },
    }
    assert api.call("project.tree")["nodes"] == before


def test_the_places_are_remembered_for_the_tool_and_the_project(qtbot, api):
    first, second = _categories(api)[:2]
    dialog = _dialog(qtbot, api)
    _pick(dialog, first)
    dialog.select("rig")
    _pick(dialog, second)
    dialog._on_ok()
    again = _dialog(qtbot, api, name="ben")
    assert [again.place(slot["key"]) for slot in SLOTS] == [first, first, second]
    assert again.ok_button.isEnabled()
    other = _dialog(qtbot, api, tool="another_tool")
    assert [other.place(slot["key"]) for slot in SLOTS] == ["", "", ""]


def test_a_remembered_category_that_is_gone_opens_empty(qtbot, api):
    from tik_manager5_hub.views.picker_dialog import layout_store

    first = _categories(api)[0]
    dialog = _dialog(qtbot, api)
    _pick(dialog, first)
    dialog._on_ok()
    store = layout_store()
    key = dialog._memory_key()
    remembered = dict(store.value(key))
    remembered["rig"] = "no-such-category"
    store.setValue(key, remembered)
    again = _dialog(qtbot, api)
    assert [again.place(slot["key"]) for slot in SLOTS] == [first, first, ""]
    assert not again.ok_button.isEnabled()


def test_the_tree_stops_at_categories_and_shows_the_main_window_s_icons(qtbot, api):
    dialog = _dialog(qtbot, api)
    kinds = {item.data(0, NODE_ROLE)["kind"] for item in dialog._items.values()}
    assert "category" in kinds and "work" not in kinds
    assert all(not item.icon(0).isNull() for item in dialog._items.values())


def test_a_task_is_no_place(qtbot, api):
    nodes = api.call("project.tree")["nodes"]
    task = next(node["id"] for node in nodes if node["kind"] == "task")
    dialog = _dialog(qtbot, api)
    _pick(dialog, task)
    assert [dialog.place(slot["key"]) for slot in SLOTS] == ["", "", ""]


def test_ask_slots_shows_the_window_and_gives_its_answer(qtbot, api, monkeypatch):
    from tik_manager5_hub import data_work

    seen = {}

    def ask(self):
        seen.update(
            tool=self.tool, keys=[slot["key"] for slot in self.slots], name=self.name.text()
        )
        return {"root": "r", "name": "anna", "places": {}}

    monkeypatch.setattr(SlotsDialog, "ask", ask)
    assert data_work.ask_slots(api, "auto_face", SLOTS, "anna") == {
        "root": "r",
        "name": "anna",
        "places": {},
    }
    assert seen == {"tool": "auto_face", "keys": ["model", "shapes", "rig"], "name": "anna"}


def test_in_dcc_asks_on_the_project_given(qtbot, project, monkeypatch):
    from tik_manager5_hub import in_dcc

    seen = {}

    def ask(self):
        seen["root"] = self.api.project_root
        return None

    monkeypatch.setattr(SlotsDialog, "ask", ask)
    assert in_dcc.ask_slots(str(project[0]), "auto_face", SLOTS, "anna") is None
    assert seen["root"] == str(project[0])
