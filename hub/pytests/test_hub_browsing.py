"""Browsing (TM5-157): multi-select, recursive works, root and batch tasks, task kinds,
filters per pane, chips and sort."""

from __future__ import annotations

from PySide6.QtCore import QItemSelectionModel

from tik_manager5_hub.browse import categories_for, filter_works, tree_matches


def _node(window, kind, label):
    return next(n for n in window.nodes if n["kind"] == kind and n["label"] == label)


def _rows(view, key="label"):
    from tik_manager5_hub.views.works_panel import ITEM_ROLE

    return [view.item(i).data(ITEM_ROLE)[key] for i in range(view.count())]


def _labels(view):
    return _rows(view)


def _pick(window, *nodes):
    tree = window.tree_panel.tree
    tree.clearSelection()
    for i, node in enumerate(nodes):
        item = window.tree_panel._items[node["id"]]
        flag = QItemSelectionModel.SelectionFlag
        tree.setCurrentItem(item, 0, flag.ClearAndSelect if i == 0 else flag.Select)
    window.settle()


def test_subprojects_list_their_tasks_works_and_everything_below(window, project):
    window.open_project(str(project[0]))
    window.settle()
    sh10 = _node(window, "subproject", "SH0010")
    _pick(window, sh10)
    assert sorted(_labels(window.works_panel.works)) == [
        "anim_Animation_blocking",
        "anim_Animation_main",
        "comp_Comp_main",
        "light_Lighting_main",
    ]
    rows = {w["label"]: w for w in window.works_panel.shown_works()}
    assert rows["light_Lighting_main"]["category_label"] == "light / Lighting"
    assert rows["anim_Animation_main"]["version_count"] == 6

    seq = _node(window, "subproject", "SEQ010")
    _pick(window, seq)
    assert not window.works_panel.lists.isVisible()  # no tasks directly in SEQ010
    window.tree_panel.everything_below.setChecked(True)
    window.settle()
    assert len(_labels(window.works_panel.works)) == 5  # SH0010's four and SH0020's layout

    # Ctrl-picking two subprojects lists both (TM4's multi-subproject selection).
    window.tree_panel.everything_below.setChecked(False)
    hero = _node(window, "subproject", "Hero")
    _pick(window, hero, sh10)
    assert window.works_panel.title.text() == "2 selected"
    assert len(_labels(window.works_panel.works)) == 7


def test_filter_chips_and_sort(window, project, tmp_path):
    window.open_project(str(project[0]))
    window.settle()
    window.tree_panel.everything_below.setChecked(True)
    _pick(window, _node(window, "subproject", "Assets"), _node(window, "subproject", "Sequences"))
    panel = window.works_panel
    assert len(_labels(panel.works)) == 9
    panel.work_filter.setText("anim main")
    assert _labels(panel.works)[0] == "anim_Animation_main"
    panel.work_filter.setText("nuke")
    assert _labels(panel.works) == ["comp_Comp_main"]
    panel.work_filter.clear()
    panel.set_sort("versions")
    assert _labels(panel.works)[0] == "anim_Animation_main"  # six versions
    assert panel.works_title.text() == "Works"
    assert panel.filters.property("role") == "filter-menu"
    panel.chips["mine"].setChecked(True)
    # Records name the person; the actor is "<person>@<host>" and must never be matched.
    me = window.api.project["principal"]["id"]
    assert panel.me == me and "@" not in me
    assert _labels(panel.works) == []  # the sample's works are Arda's, not this user's
    # Filtering shows in yellow: the menu with how many are on, the title with a count.
    assert panel.filters.property("role") == "filter-menu-active"
    assert panel.filters.text() == "1"
    assert panel.works_title.property("role") == "section-filtered"
    assert panel.works_title.text().endswith("0 / 9")
    # Save a version of Arda's anim work and make a work of one's own: both are Mine.
    light = _node(window, "work", "light_Lighting_main")
    anim = _node(window, "work", "anim_Animation_main")
    source = tmp_path / "anim.ma"
    source.write_text("mine")
    window.api.call(
        "works.create_from_file",
        category_id=anim["parent_id"],
        name="main",
        file_path=str(source),
    )
    source = tmp_path / "extra.ma"
    source.write_text("mine too")
    window.api.call(
        "works.create_from_file",
        category_id=light["parent_id"],
        name="extra",
        file_path=str(source),
    )
    window.reload()
    window.settle()
    _pick(window, _node(window, "subproject", "Assets"), _node(window, "subproject", "Sequences"))
    assert sorted(_labels(panel.works)) == ["anim_Animation_main", "light_Lighting_extra"]
    assert panel.works_title.text().endswith("2 / 10")
    assert not panel.chips["this_dcc"].isEnabled()  # the hub runs on its own
    assert not panel.chips["assigned"].isEnabled()  # no one is assigned to a task
    assert panel.chips["assigned"].toolTip() == panel.NO_ASSIGNMENTS
    # The sort and chips are remembered per project.
    window.remember_selection()
    saved = window.settings.selection_for(window.api.project_root)["browse"]
    assert saved["sort"] == "versions" and saved["mine"] and saved["everything_below"]

    panel.filters.clear()
    assert panel.works_title.text() == "Works"

    # Pills: Enter keeps a word; a work shows when it matches any kept word.
    panel.work_filter.setText("nuke")
    panel.work_filter.commit()
    assert panel.work_filter.keywords == ["nuke"] and panel.work_filter.text() == ""
    assert panel.work_filter.field.property("role") == "filter-active"
    panel.work_filter.setText("rig")
    panel.work_filter.commit()
    assert sorted(_labels(panel.works)) == sorted(
        ["comp_Comp_main"] + [w["label"] for w in panel._all_works if "rig" in w["label"]]
    )
    panel.work_filter.field.backspace_on_empty.emit()  # Backspace drops the newest pill
    assert panel.work_filter.keywords == ["nuke"]
    assert _labels(panel.works) == ["comp_Comp_main"]
    panel.clear_filters()
    panel._refilter_works()
    assert len(_labels(panel.works)) == 10
    assert panel.work_filter.field.property("role") == "filter"

    anim = _node(window, "work", "anim_Animation_main")
    window.reveal(anim["parent_id"], anim["id"])
    window.settle()
    panel.version_filter.setText("silhouette")
    assert _rows(panel.versions, "number") == [2]  # "Refined silhouette, fixed the collar"
    panel.version_filter.commit()
    panel.version_filter.setText("v005")
    assert _rows(panel.versions, "number") == [5, 2]
    assert panel.versions_title.property("role") == "section-filtered"
    panel.version_filter.clear()
    assert _rows(panel.versions, "number") == [7, 6, 5, 4, 3, 2, 1]
    assert panel.versions_title.text() == "Versions"


def test_tree_filter_keeps_parents_and_task_kinds(window, project):
    window.open_project(str(project[0]))
    window.settle()
    panel = window.tree_panel
    panel.filter.setText("light")
    visible = {panel.nodes[i]["label"] for i, item in panel._items.items() if not item.isHidden()}
    assert {"Sequences", "SEQ010", "SH0010", "light", "Lighting"} <= visible
    assert "Hero" not in visible and "anim" not in visible
    panel.filter.clear()
    assert not any(item.isHidden() for item in panel._items.values())
    assert _node(window, "task", "rig")["task_kind"] == "asset"
    assert _node(window, "task", "comp")["task_kind"] == "shot"


def test_tasks_at_the_root_and_in_several_subprojects(window, project, dialogs):
    window.open_project(str(project[0]))
    window.settle()
    panel = window.tree_panel
    panel.tree.clearSelection()
    window.settle()
    assert panel.add_task_action.isEnabled()  # nothing picked: the project root
    dialogs.answers = [{"name": "main"}]
    window.new_task(panel.task_targets())
    window.settle()
    root_task = _node(window, "task", "main")
    assert root_task["parent_id"] == panel.root_node()["id"]
    assert root_task["task_kind"] == "global"

    sh10, sh20 = _node(window, "subproject", "SH0010"), _node(window, "subproject", "SH0020")
    _pick(window, sh10, sh20)
    targets = panel.task_targets()
    assert [t["id"] for t in targets] == [sh10["id"], sh20["id"]]
    # "light" exists under SH0010: the batch writes nothing, and says where.
    dialogs.answers = [{"name": "light"}]
    window.new_task(targets)
    window.settle()
    dialog = dialogs.seen[-1]
    assert "SH0010" in dialog.problem.text() and "Nothing was created" in dialog.problem.text()
    assert not any(
        n["kind"] == "task" and n["label"] == "light" and n["parent_id"] == sh20["id"]
        for n in window.nodes
    )
    dialogs.answers = [{"name": "fx"}]
    window.new_task(targets)
    window.settle()
    made = [n["parent_id"] for n in window.nodes if n["kind"] == "task" and n["label"] == "fx"]
    assert sorted(made) == sorted([sh10["id"], sh20["id"]])


def test_browse_functions_without_a_window():
    nodes = {
        "p": {"id": "p", "kind": "project", "parent_id": None, "label": "P"},
        "s": {"id": "s", "kind": "subproject", "parent_id": "p", "label": "Shots"},
        "s1": {"id": "s1", "kind": "subproject", "parent_id": "s", "label": "SH010"},
        "t": {"id": "t", "kind": "task", "parent_id": "s1", "label": "anim"},
        "c": {"id": "c", "kind": "category", "parent_id": "t", "label": "Animation"},
    }
    assert categories_for(nodes, [nodes["s"]]) == []
    assert [c["id"] for c in categories_for(nodes, [nodes["s"]], True)] == ["c"]
    assert tree_matches(nodes, "") is None
    assert tree_matches(nodes, "anim") == {"p", "s", "s1", "t", "c"}
    works = [
        {"id": "1", "label": "a", "created_by": "arda", "dcc": "maya", "task_assignees": []},
        {"id": "2", "label": "b", "created_by": "anil", "dcc": "Nuke", "task_assignees": ["arda"]},
    ]
    assert [w["id"] for w in filter_works(works, mine=True, me="arda")] == ["1"]
    # Saving a version of someone else's work makes it yours too.
    works[1]["version_authors"] = ["anil", "arda"]
    assert [w["id"] for w in filter_works(works, mine=True, me="arda")] == ["1", "2"]
    assert filter_works(works, mine=True, me="") == []
    del works[1]["version_authors"]
    # Several queries (pills): any of them matches.
    assert [w["id"] for w in filter_works(works, ["a", "nuke"])] == ["1", "2"]
    assert [w["id"] for w in filter_works(works, ["nuke"])] == ["2"]
    assert len(filter_works(works, [])) == 2
    assert [w["id"] for w in filter_works(works, assigned=True, me="arda")] == ["2"]
    assert [w["id"] for w in filter_works(works, this_dcc=True, dcc="nuke")] == ["2"]
    assert [w["id"] for w in filter_works(works, sort="creator")] == ["2", "1"]


def test_refiltering_keeps_the_selected_work_without_reading_it_again(window, project, monkeypatch):
    """Typing in "Filter works", a chip or the sort keep the selected work while it stays
    listed, without reading its versions or checking its files again; a reload still
    reads them (versions from other machines come in there)."""
    window.open_project(str(project[0]))
    window.settle()
    window.tree_panel.everything_below.setChecked(True)
    _pick(window, _node(window, "subproject", "Assets"), _node(window, "subproject", "Sequences"))
    panel = window.works_panel
    anim = _node(window, "work", "anim_Animation_main")
    panel.set_works(panel._all_works, anim["id"])
    window.settle()
    version_id = panel.selected_version()["id"]
    calls = []
    real_call = window.api.call

    def counting(method, **kwargs):
        calls.append(method)
        return real_call(method, **kwargs)

    monkeypatch.setattr(window.api, "call", counting)
    picked = []
    panel.work_selected.connect(lambda work: picked.append(work and work["label"]))
    for text in ("a", "an", "ani", "anim"):
        panel.work_filter.setText(text)
        window.settle()
    panel.set_sort("versions")
    window.settle()
    assert picked == []
    assert "work_versions.details" not in calls and "files.exist" not in calls
    assert panel.selected_work()["id"] == anim["id"]
    assert panel.selected_version()["id"] == version_id
    # Filtering the selected work out selects the first work left, and reads it.
    panel.work_filter.setText("nuke")
    window.settle()
    assert picked == ["comp_Comp_main"]
    assert calls.count("work_versions.details") == 1
    # A reload reads the selected work's versions again even though it stays selected.
    calls.clear()
    panel.set_works(panel._all_works)
    window.settle()
    assert picked == ["comp_Comp_main", "comp_Comp_main"]
    assert calls.count("work_versions.details") == 1
