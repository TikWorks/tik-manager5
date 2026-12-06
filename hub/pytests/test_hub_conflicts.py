"""Resolve Conflict: two people changed the same field at the same time; the hub shows
which, and keeping one value settles it for everyone (docs/decisions/0003)."""

from __future__ import annotations

import pytest

from conftest import sample


@pytest.fixture
def conflicted(window, project):
    """SH0010 renamed by Arda and Adam at once, and the project's fps set by both."""
    root = project[0]
    window.open_project(str(root))
    window.settle()
    shot = next(n for n in window.nodes if n["label"] == "SH0010")
    project_id = window.tree_panel.root_node()["id"]
    name = sample("conflict", str(root), shot["id"], "label", '"SH0010A"', '"SH0011"')
    fps = sample("conflict", str(root), project_id, "metadata.fps", "24", "25")
    window.reload()
    window.settle()
    return {"shot": shot["id"], "project": project_id, "name": name, "fps": fps}


def _node(window, node_id):
    return next(n for n in window.nodes if n["id"] == node_id)


def test_the_tree_says_what_conflicts_and_offers_resolve(window, conflicted):
    tree = window.tree_panel
    assert tree.conflict_button.isVisible()
    assert tree.conflict_button.text().endswith("2 conflicts need a decision")
    shot = _node(window, conflicted["shot"])
    tip = tree._items[shot["id"]].toolTip(0)
    assert "at the same time" in tip and "Resolve Conflict" in tip
    actions = [a.text() for a in tree.build_menu(shot).actions()]
    assert actions[0] == "Resolve Conflict..."


def test_keep_the_other_name(window, conflicted, dialogs):
    shot = _node(window, conflicted["shot"])
    shown = shot["label"]
    other = "SH0010A" if shown == "SH0011" else "SH0011"
    other_id = conflicted["name"]["arda"] if other == "SH0010A" else conflicted["name"]["adam"]

    def pick(d):
        (choice,) = d.choices
        assert choice.conflict["field"] == "label"
        assert choice.chosen()["shown"]  # the value shown now starts picked
        assert len(choice.buttons) == 2
        choice.pick(other_id)

    dialogs.answers = [{"_before": pick}]
    window.resolve_conflict(shot)
    window.settle()
    assert _node(window, conflicted["shot"])["label"] == other
    assert not _node(window, conflicted["shot"])["conflicts"]
    assert f"Kept “{other}” as the name" in window.status_text.text()
    assert window.tree_panel.conflict_button.text().endswith("1 conflict needs a decision")


def test_next_conflict_resolves_project_metadata(window, conflicted, dialogs):
    seen = []

    def keep(d):
        seen.extend(c.conflict["field"] for c in d.choices)

    # The project's own conflict is first or second; walk until it comes up.
    dialogs.answers = [{"_before": keep}, {"_before": keep}]
    window.show_next_conflict()
    window.settle()
    if "metadata.fps" not in seen:
        window.show_next_conflict()
        window.settle()
    assert "metadata.fps" in seen
    fps = window.api.call("metadata.get", record_id=conflicted["project"])["items"]
    assert not next(i for i in fps if i["key"] == "fps")["conflicted"]


def test_someone_settled_it_already(window, conflicted, dialogs):
    shot = _node(window, conflicted["shot"])
    window.api.call(
        "conflicts.resolve",
        target_id=shot["id"],
        field="label",
        annotation_id=conflicted["name"]["shown"],
    )
    window.resolve_conflict(shot)
    assert not dialogs.seen
    assert "someone settled it already" in window.status_text.text()


def test_field_names_read_plainly():
    from tik_manager5_hub.views.conflict_dialog import field_name, summary_text

    assert field_name("label") == "name"
    assert field_name("note") == "notes"
    assert field_name("metadata.fps") == "fps (metadata)"
    assert summary_text(0) == "" and summary_text(1) == "1 conflict needs a decision"
    assert summary_text(3) == "3 conflicts need a decision"


def test_conflicting_notes_on_a_work_version(window, project, dialogs):
    root = project[0]
    window.open_project(str(root))
    window.settle()
    work = next(n for n in window.nodes if n["kind"] == "work")
    version = window.api.call("work_versions.list", work_id=work["id"])["records"][0]
    notes = sample("conflict", str(root), version["id"], "note", '"blocking done"', '"wip"')
    window.reload()
    window.settle()

    def keep_wip(d):
        (choice,) = d.choices
        assert choice.conflict["field"] == "note"
        choice.pick(notes["adam"])

    dialogs.answers = [{"_before": keep_wip}]
    window.resolve_conflict({**version, "kind": "work_version", "number_text": "v001"})
    window.settle()
    assert "Kept “wip” as the notes of the work version “v001”" in (window.status_text.text())
    assert not window.api.call("conflicts.list", record_id=version["id"])["conflicts"]
