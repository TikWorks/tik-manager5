"""Send to Review in the hub (TM5-200): the dialog and its menu entries, the tick box in
Create Preview and Publish Scene, and the open notes a new version answers."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QDialog, QLabel, QPushButton

from tik_manager5.engine import Engine, Principal
from tik_manager5_hub import theme
from tik_manager5_hub.api import HubError
from tik_manager5_hub.views.thumbs import thumbnails
from tik_manager5_hub.views.works_panel import WorksPanel

NO_PREVIEW = "No preview: reviewers will see the thumbnail."


@pytest.fixture
def shown(window, project):
    """The hub on the sample's Hero model work, its newest version picked."""
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(info["hero_model_category_id"], info["hero_model_work_id"])
    window.settle()
    assert window.works_panel.selected_version()["id"] == info["hero_model_latest"]
    return window


def _arda(project) -> Engine:
    return Engine.open(project[0], Principal("arda", "Arda Kutlu", "user"), host="ws-arda")


@pytest.fixture
def jane(project):
    """Jane Doe reviews on another machine: her own engine on the same project."""
    person = _arda(project).create_principal(project[1]["project_id"], "Jane Doe", "user", "")
    return Engine.open(project[0], Principal(person.id, "Jane Doe", "user"), host="ws-jane")


@pytest.fixture
def maya_window(qtbot, settings, fake_maya, project):
    """The hub attached to the stand-in Maya, whose scene is version 1 of a new work."""
    from tik_manager5_hub.api import connect_dcc
    from tik_manager5_hub.main_window import MainWindow

    api = connect_dcc(str(fake_maya))
    win = MainWindow(api, settings, live_updates=False)
    qtbot.addWidget(win)
    win.show()
    win.attach_dcc()
    assert win.open_project(str(project[0]))
    win.settle()
    saved = api.call(
        "dcc.save_new_work",
        category_id=project[1]["anim_category_id"],
        name="review",
        notes="first",
    )
    assert saved["ok"], saved
    win.refresh_dcc_state()
    win.reveal_work(saved["work_id"], saved["work_version_id"])
    win.settle()
    yield win
    win.background.shutdown()
    api.close_project()


def _version(window) -> dict:
    return window.works_panel.selected_version()


def _reviews(engine, version_id) -> list[dict]:
    engine.refresh()
    return engine.reviews_of(version_id)


def _entry(window, text) -> QAction | None:
    """The selected version's right-click entry ``text``."""
    menu = window.build_version_menu(_version(window))
    window._test_menu = menu  # the action dies with its menu
    return next((a for a in menu.actions() if a.text() == text), None)


def _notes_on(jane, window, *texts) -> list[str]:
    """Jane asks for a retake of the shown version, with a note per text."""
    vid = _version(window)["id"]
    jane.refresh()
    review = jane.send_to_review(vid)
    notes = [jane.add_review_note(review.id, text).id for text in texts]
    jane.decide_review(vid, "retake", "tighten it")
    for _ in range(100):  # a DCC's sidecar reads other machines' changes a moment later
        window.refresh_versions()
        window.settle()
        summary = _version(window)["review"]
        if summary and summary["state"] == "retake" and summary["open_notes"] == len(notes):
            return notes
        QTest.qWait(50)
    raise AssertionError("the hub never saw the notes")


def _add_preview(engine, version_id, label):
    folder = Path(engine.new_preview_folder(version_id))
    folder.mkdir(parents=True, exist_ok=True)
    movie = folder / "shot_review.mp4"
    movie.write_bytes(b"movie")
    return engine.record_preview(version_id, folder, [("review", movie)], label=label).id


def _box(dialog, note_id) -> QCheckBox:
    return dialog.findChild(QCheckBox, f"open_note:{note_id}")


def _refuse(monkeypatch, window, method, message, kind="PermissionDenied"):
    transport = window.api._transport

    def answer(asked, params):
        if asked == method:
            raise HubError(message, kind)
        return transport(asked, params)

    monkeypatch.setattr(window.api, "_transport", answer)


# -- the dialog and the menus ------------------------------------------------------------
@pytest.mark.parametrize("tab", [WorksPanel.WORKS, WorksPanel.PUBLISH])
@pytest.mark.parametrize("where", ["right-click", "details"])
def test_send_from_the_version_menu_writes_a_review(shown, jane, dialogs, tab, where):
    shown.works_panel.set_tab(tab)
    shown.settle()
    vid = _version(shown)["id"]
    dialogs.answers = [{"note": " Look at the landing "}]
    if where == "details":
        shown.details.findChild(QAction, "send_to_review").trigger()
    else:
        _entry(shown, "Send to Review").trigger()
    shown.settle()
    assert dialogs.seen[0].windowTitle() == "Send to Review"
    (review,) = _reviews(jane, vid)
    assert review["note"] == "Look at the landing" and review["state"] == "in_review"
    assert _version(shown)["review"]["state"] == "in_review"  # the row says so
    assert shown.status_text.text().startswith("Sent v")


def test_a_cancelled_dialog_sends_nothing(shown, jane, dialogs):
    dialogs.answers = [None]
    assert shown.send_to_review(_version(shown)) is False
    assert _reviews(jane, _version(shown)["id"]) == []


def test_a_refused_send_says_why_in_the_dialog(shown, jane, dialogs, monkeypatch):
    _refuse(monkeypatch, shown, "reviews.send", "Sending needs Artist.")
    assert shown.send_to_review(_version(shown)) is False
    (dialog,) = dialogs.seen
    assert dialog.problem.text() == "Sending needs Artist." and dialog.ok_button.isEnabled()
    assert _reviews(jane, _version(shown)["id"]) == []


def test_dialog_offers_previews_only_when_there_are_several(shown, project, jane, dialogs):
    vid, arda = _version(shown)["id"], _arda(project)
    first = _add_preview(arda, vid, "blocking")
    dialogs.answers = [None]
    shown.send_to_review(_version(shown))
    assert "preview" not in dialogs.seen[0].fields
    assert dialogs.seen[0].values()["preview"] == first
    second = _add_preview(arda, vid, "polish")
    dialogs.answers = [{"preview": first}]
    assert shown.send_to_review(_version(shown))
    combo = dialogs.seen[1].fields["preview"]
    assert [combo.itemData(i) for i in range(combo.count())] == [second, first]
    assert [combo.itemText(i) for i in range(combo.count())] == ["polish (newest)", "blocking"]
    assert NO_PREVIEW not in _texts(dialogs.seen[1])
    (review,) = _reviews(jane, vid)
    assert jane.get(review["id"]).body["preview"] == first


def _texts(widget) -> list[str]:
    return [label.text() for label in widget.findChildren(QLabel) if not label.isHidden()]


def test_no_preview_line(shown, dialogs):
    dialogs.answers = [None]
    shown.send_to_review(_version(shown))
    assert NO_PREVIEW in _texts(dialogs.seen[0])
    assert dialogs.seen[0].values()["preview"] is None


def test_a_publish_version_shows_its_works_preview(shown, project, dialogs):
    """The engine sends the work version's preview for a publish without one: the dialog
    offers it, and does not say that there is none."""
    shown.works_panel.set_tab(shown.works_panel.PUBLISH)
    shown.settle()
    version = _version(shown)
    record = {**version["record"], "body": {**version["record"]["body"], "previews": []}}
    bare = dict(version, record=record)
    dialogs.answers = [None, None, None]
    shown.send_to_review(bare)
    assert NO_PREVIEW in _texts(dialogs.seen[0])
    made = _add_preview(_arda(project), version["source_id"], "blocking")
    shown.send_to_review(bare)
    assert NO_PREVIEW not in _texts(dialogs.seen[1])
    assert dialogs.seen[1].values()["preview"] == made
    # One of its own goes as it is.
    record = {**version["record"], "body": {**version["record"]["body"], "previews": ["preview"]}}
    shown.send_to_review(dict(version, record=record))
    assert NO_PREVIEW not in _texts(dialogs.seen[2])
    assert dialogs.seen[2].values()["preview"] is None


def test_a_publish_version_goes_though_its_work_version_is_not_here(
    shown, project, jane, dialogs, monkeypatch
):
    """The engine sends it with its own media: only the choice of previews is left out."""
    source, asked = [], shown.api._transport

    def missing(method, params):
        if method == "reviews.send_options" and params["version_id"] != version["id"]:
            source.append(params["version_id"])
            raise HubError("record not found", "RecordNotFound")
        return asked(method, params)

    shown.works_panel.set_tab(WorksPanel.PUBLISH, True)
    shown.settle()
    version = _version(shown)
    body = {**version["record"]["body"], "previews": []}
    version = dict(version, record={**version["record"], "body": body})
    monkeypatch.setattr(shown.api, "_transport", missing)
    dialogs.answers = [{"note": "cameras"}]
    assert shown.send_to_review(version) is True
    assert source == [body["work_version_id"]]
    assert NO_PREVIEW in _texts(dialogs.seen[0])
    assert _reviews(jane, version["id"])[0]["note"] == "cameras"


def test_a_dcc_without_reviews_asks_to_be_updated(shown, dialogs, monkeypatch):
    _refuse(monkeypatch, shown, "reviews.send_options", "method not found", "MethodNotFound")
    assert shown.send_to_review(_version(shown)) is False
    assert dialogs.seen == []
    assert shown.status_text.text() == "Update Tik Manager in the DCC to send for review"


def test_for_list_is_the_assignable_people(shown, jane, dialogs, qtbot):
    people = shown.api.call("tasks.people")["people"]

    def ask_jane(dialog):
        # The list's search icon and a thumbnail read at once can hang (views.thumbs).
        qtbot.waitUntil(lambda: not thumbnails()._queued, timeout=5000)
        button = dialog.findChild(QPushButton, "review_for")
        assert button.text() == "Everyone" and dialog.values()["reviewers"] == []
        button.click()
        picker = dialog.pick_people()
        rows = [picker.list.item(i) for i in range(picker.list.count())]
        assert [picker.item_for(p["id"]) in rows for p in people] == [True] * len(rows)
        assert all(row.checkState() == Qt.CheckState.Unchecked for row in rows)
        picker.item_for(jane.principal.id).setCheckState(Qt.CheckState.Checked)
        assert button.text() == "Jane Doe"
        picker.item_for(jane.principal.id).setCheckState(Qt.CheckState.Unchecked)
        assert button.text() == "Everyone"
        picker.item_for(jane.principal.id).setCheckState(Qt.CheckState.Checked)
        picker.close()

    dialogs.answers = [{"_before": ask_jane}]
    assert shown.send_to_review(_version(shown))
    (review,) = _reviews(jane, _version(shown)["id"])
    assert review["reviewers"] == [jane.principal.id]


def test_open_notes_are_listed_unticked_and_ticks_resolve(shown, jane, dialogs):
    first, second = _notes_on(jane, shown, "Foot slides", "Elbow pops")
    number = _version(shown)["number_text"]

    def tick(dialog):
        assert not dialog.open_notes.isHidden() and dialog.open_notes.ticked() == []
        assert _box(dialog, first).accessibleName() == f"{number} · Foot slides"
        _box(dialog, first).click()

    dialogs.answers = [{"_before": tick}]
    assert shown.send_to_review(_version(shown))
    jane.refresh()
    assert jane.index.value(first, "resolved") == {"by": _version(shown)["id"]}
    assert not jane.index.value(second, "resolved")


def test_withdraw_replaces_send_while_in_review(shown, jane, dialogs):
    assert _entry(shown, "Withdraw from Review") is None
    dialogs.answers = [{}]
    assert shown.send_to_review(_version(shown))
    shown.settle()
    assert _entry(shown, "Send to Review") is None
    assert shown.details.findChild(QAction, "send_to_review").text() == "Withdraw from Review"
    _entry(shown, "Withdraw from Review").trigger()
    shown.settle()
    assert _reviews(jane, _version(shown)["id"])[0]["state"] == "withdrawn"
    assert _entry(shown, "Withdraw from Review") is None
    assert _entry(shown, "Send to Review").isEnabled()


def test_a_refused_withdraw_shows_the_engines_message(shown, dialogs, monkeypatch):
    dialogs.answers = [{}]
    shown.send_to_review(_version(shown))
    _refuse(monkeypatch, shown, "reviews.withdraw", "Withdrawing needs Review.")
    shown.withdraw_review(_version(shown))
    shown.settle()
    assert "Withdrawing needs Review." in shown.status_text.text()


def test_a_version_sent_meanwhile_is_not_sent_again(shown, jane, dialogs):
    stale = _version(shown)
    jane.send_to_review(stale["id"], "mine")
    assert shown.send_to_review(stale) is False
    assert dialogs.seen == [] and "in review already" in shown.status_text.text()
    shown.settle()
    assert _version(shown)["review"]["state"] == "in_review"


def test_open_note_rows(qtbot):
    from tik_manager5_hub.views.send_review import OpenNotes

    def note(i, text, frame=None, kind="work_version"):
        row = {"id": i, "text": text, "frame": frame}
        return {**row, "version_number": 12, "version_kind": kind}

    widget = OpenNotes()
    qtbot.addWidget(widget)
    widget.set_notes([])
    assert widget.isHidden() and widget.ticked() == []
    long = "arm pops\nand " + "the elbow too " * 30
    widget.set_notes(
        [note("a", "arm pops", 1004), note("b", "fix & go", 0, "publish_version"), note("c", long)]
    )
    # Wide enough for the two short rows in this machine's font, never for the long one.
    wide = _box(widget, "a").fontMetrics().horizontalAdvance("publish v012 · f0 · fix & go") + 160
    widget.resize(wide, 120)
    widget.show()
    # Windows lays the rows out after show() returns; the text is cut again on that resize.
    qtbot.waitUntil(lambda: _box(widget, "a").width() > wide - 100)
    assert _box(widget, "a").text() == "v012 · f1004 · arm pops"
    assert _box(widget, "b").text() == "publish v012 · f0 · fix && go"
    assert _box(widget, "c").text().startswith("v012 · arm pops and the")
    assert _box(widget, "c").text().endswith("…") and _box(widget, "c").toolTip() == long
    assert widget.width() == wide
    _box(widget, "b").click()
    assert widget.ticked() == ["b"]


def test_the_open_notes_sit_tight_in_a_dialog_with_room_to_spare(qtbot):
    """New Version is taller than its fields: the room does not go around the heading."""
    from tik_manager5_hub.views.dialogs import FormDialog
    from tik_manager5_hub.views.send_review import OpenNotes

    dialog = FormDialog(None, "New Version")
    qtbot.addWidget(dialog)
    notes = dialog.add_notes("notes", "Notes")
    widget = OpenNotes()
    dialog.add_widget(widget)
    widget.set_notes(
        [
            {"id": n, "version_number": 3, "version_kind": "work_version", "text": n}
            for n in ("a", "b", "c")
        ]
    )
    dialog.resize(460, 700)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.height() == 700 and widget.width() > 300)
    heading, tick = widget.findChild(QLabel), _box(dialog, "a")

    def top(child):
        return child.mapTo(dialog, child.rect().topLeft()).y()

    assert top(tick) - top(heading) - heading.height() <= 6
    assert heading.height() <= heading.sizeHint().height()
    assert top(heading) - top(notes) - notes.height() <= 14


def test_from_a_dcc_the_other_ways_look_like_buttons(qtbot):
    from tik_manager5_hub.views.send_review import SendReviewDialog

    options = {"previews": [], "people": [], "open_notes": [], "state": None}
    dialog = SendReviewDialog(
        None, options, {"number_text": "v004"}, changed="v004", can_preview=True
    )
    qtbot.addWidget(dialog)
    for name in ("choice_new_version", "choice_preview"):
        button = dialog.findChild(QPushButton, name)
        assert button.property("role") == dialog.cancel_button.property("role")
    changed = dialog.fields["changed"]
    assert changed.text() == "The scene has changes that are not in v004."
    changed.ensurePolished()
    assert changed.palette().windowText().color() == dialog.palette().windowText().color()
    assert changed.property("role") != "muted"


def test_what_was_typed_fills_the_dialog_that_opens_next(qtbot):
    from tik_manager5_hub.views.send_review import SendReviewDialog

    note = {"text": "arm pops", "frame": None, "version_number": 1, "version_kind": "work_version"}
    options = {
        "previews": [{"id": "new", "label": ""}, {"id": "old", "label": ""}],
        "people": [{"id": "jane", "name": "Jane Doe"}],
        "open_notes": [dict(note, id="a"), dict(note, id="b")],
    }
    kept = {"note": "Landing", "preview": "old", "reviewers": ["jane"], "answered": ["b", "gone"]}
    version = {"kind": "work_version", "label": "main v002"}
    dialog = SendReviewDialog(None, options, version, kept=kept)
    qtbot.addWidget(dialog)
    assert dialog.values() == dict(kept, answered=["b"])
    assert dialog.people_button.text() == "Jane Doe"


# -- Create Preview ----------------------------------------------------------------------
def test_create_preview_tick_sends_with_the_label(maya_window, jane, dialogs, settings):
    window = maya_window
    dialogs.answers = [{"start": "1", "end": "2", "label": "blocking", "send_review": True}]
    assert window.create_preview()
    assert window.status_text.text().endswith(". Sent for review.")
    window.settle()
    vid = _version(window)["id"]
    (review,) = _reviews(jane, vid)
    (preview,) = jane.previews_of(vid)
    assert review["note"] == "blocking"
    assert jane.get(review["id"]).body["preview"] == preview["annotation_id"]
    assert _version(window)["review"]["state"] == "in_review"
    # Remembered, apart from Publish Scene's.
    assert type(settings).load(settings.path).extra["ui"]["preview_send_to_review"] is True
    dialogs.answers = [None]
    window.create_preview()
    assert dialogs.seen[-1].fields["send_review"].isChecked()
    # In review already: the new preview is made, and the artist hears it was not sent.
    dialogs.answers = [{"start": "1", "end": "2", "label": "again"}]
    assert window.create_preview()
    assert "in review already" in window.status_text.text()
    window.settle()
    assert len(_reviews(jane, vid)) == 1 and len(jane.previews_of(vid)) == 2


def _around_the_preview(monkeypatch, window, before=None, after=None):
    """Run ``before()`` as the DCC is asked for a preview, and pass its answer through
    ``after``. Returns the ``reviews.send`` calls the hub makes."""
    transport, sent = window.api._transport, []

    def answer(method, params):
        if method == "reviews.send":
            sent.append(params)
        if method != "dcc.create_preview":
            return transport(method, params)
        if before:
            before()
        result = transport(method, params)
        return after(result) if after else result

    monkeypatch.setattr(window.api, "_transport", answer)
    return sent


def test_create_preview_sends_the_preview_it_made(maya_window, jane, dialogs, monkeypatch):
    """Jane previews the same version a moment later: the artist's own one is sent."""
    window = maya_window
    vid = _version(window)["id"]
    made = {}

    def jane_previews_too(result):
        made.update(result)
        jane.refresh()
        made["janes"] = _add_preview(jane, vid, "mine")
        return result

    sent = _around_the_preview(monkeypatch, window, after=jane_previews_too)
    dialogs.answers = [{"start": "1", "end": "2", "label": "blocking", "send_review": True}]
    assert window.create_preview()
    window.settle()
    (review,) = _reviews(jane, vid)
    assert [p["annotation_id"] for p in jane.previews_of(vid)] == [
        made["janes"],
        made["preview_id"],
    ]
    assert jane.get(review["id"]).body["preview"] == made["preview_id"]
    (call,) = sent
    params = {k: v for k, v in call.items() if k != "handle"}
    assert params == {"version_id": vid, "preview": made["preview_id"], "note": "blocking"}


def test_create_preview_sends_the_version_the_dcc_previewed(
    maya_window, jane, dialogs, monkeypatch
):
    """The scene became version 2 in the DCC while the dialog was open."""
    window = maya_window
    first = _version(window)["id"]
    moved = {}

    def new_version():
        moved.update(window.api.call("dcc.increment_version", notes="second"))
        assert moved["ok"], moved

    _around_the_preview(monkeypatch, window, before=new_version)
    dialogs.answers = [{"start": "1", "end": "2", "send_review": True}]
    assert window.create_preview()
    window.settle()
    second = moved["work_version_id"]
    assert second != first and _reviews(jane, first) == []
    (review,) = _reviews(jane, second)
    (preview,) = jane.previews_of(second)
    assert jane.get(review["id"]).body["preview"] == preview["annotation_id"]


@pytest.mark.parametrize("missing", [("version_id", "preview_id"), ("preview_id",)])
def test_an_older_bridge_makes_the_preview_and_sends_nothing(
    maya_window, jane, dialogs, monkeypatch, missing
):
    window = maya_window
    sent = _around_the_preview(
        monkeypatch,
        window,
        after=lambda result: {k: v for k, v in result.items() if k not in missing},
    )
    dialogs.answers = [{"start": "1", "end": "2", "send_review": True}]
    assert window.create_preview()
    assert window.status_text.text() == (
        "Made a preview. Not sent to review: update Tik Manager in this DCC."
    )
    window.settle()
    vid = _version(window)["id"]
    assert sent == [] and _reviews(jane, vid) == [] and len(jane.previews_of(vid)) == 1


def test_create_preview_sends_nothing_without_the_tick(maya_window, jane, dialogs):
    dialogs.answers = [{"start": "1", "end": "2"}]
    assert maya_window.create_preview()
    assert dialogs.seen[-1].fields["send_review"].isChecked() is False
    assert "Sent for review" not in maya_window.status_text.text()
    maya_window.settle()
    assert _reviews(jane, _version(maya_window)["id"]) == []


def test_a_refused_send_keeps_the_preview(maya_window, jane, dialogs, monkeypatch):
    window = maya_window
    _refuse(monkeypatch, window, "reviews.send", "Sending needs Artist.")
    dialogs.answers = [{"start": "1", "end": "2", "send_review": True}]
    assert window.create_preview()
    assert "Sending needs Artist." in window.status_text.text()
    window.settle()
    assert _version(window)["previews"] == 1


# -- Publish Scene and New Version -------------------------------------------------------
def _publish(monkeypatch, qtbot, before) -> list:
    """The artist's run through the Publish window: ``before(window)``, then Publish."""
    from tik_manager5_hub.views.publish_window import PublishWindow

    seen = []

    def drive(window):
        seen.append(window)
        qtbot.waitUntil(lambda: bool(window.plan) and not window._busy, timeout=10000)
        window.validate()
        qtbot.waitUntil(lambda: not window._busy, timeout=10000)
        window.fix_all()
        qtbot.waitUntil(
            lambda: window.checks["forbidden_nodes"]["state"] == "ok" and not window._busy,
            timeout=10000,
        )
        window.ask_reason = lambda label: "stripped on the farm"
        window.set_ignored("turtle", True)
        window.notes.setPlainText("For lighting")
        before(window)
        window.publish()
        qtbot.waitUntil(lambda: window.result is not None, timeout=20000)
        assert window.result["ok"], window.result
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(PublishWindow, "exec", drive)
    return seen


def test_publish_scene_tick_sends_the_publish_version(
    maya_window, jane, qtbot, monkeypatch, settings
):
    window = maya_window
    first, second = _notes_on(jane, window, "Foot slides", "Elbow pops")

    def tick(publish_window):
        assert not publish_window.send_review.isChecked()
        publish_window.send_review.click()
        assert publish_window.open_notes.ticked() == []
        _box(publish_window, second).click()

    _publish(monkeypatch, qtbot, tick)
    window.publish_scene()
    assert window.status_text.text().endswith(". Sent for review.")
    window.settle()
    published = _version(window)
    assert published["kind"] == "publish_version"
    (review,) = _reviews(jane, published["id"])
    assert review["note"] == "For lighting" and review["state"] == "in_review"
    assert jane.get(review["id"]).body["open_notes"] == [second]
    assert jane.index.value(second, "resolved") == {"by": published["id"]}
    assert not jane.index.value(first, "resolved")
    ui = type(settings).load(settings.path).extra["ui"]
    assert ui["publish_send_to_review"] is True and "preview_send_to_review" not in ui


def test_publish_scene_without_open_notes_looks_as_before(maya_window, jane, qtbot, monkeypatch):
    seen = _publish(monkeypatch, qtbot, lambda _window: None)
    maya_window.publish_scene()
    maya_window.settle()
    assert seen[0].open_notes is None
    assert _reviews(jane, _version(maya_window)["id"]) == []


def test_new_version_ticks_notes_it_answers(maya_window, jane, dialogs):
    window = maya_window
    first, second = _notes_on(jane, window, "Foot slides", "Elbow pops")

    def tick(dialog):
        assert dialog.open_notes.ticked() == []
        _box(dialog, first).click()

    dialogs.answers = [{"notes": "Fixed the foot", "_before": tick}]
    window.increment_version()
    window.settle()
    made = _version(window)
    assert made["number"] == 2
    jane.refresh()
    assert jane.index.value(first, "resolved") == {"by": made["id"]}
    assert not jane.index.value(second, "resolved")
    assert _reviews(jane, made["id"]) == []


def test_a_refused_tick_keeps_the_new_version(maya_window, jane, dialogs, monkeypatch):
    window = maya_window
    (note,) = _notes_on(jane, window, "Foot slides")
    _refuse(monkeypatch, window, "reviews.resolve", "Ticking notes needs Review.")
    dialogs.answers = [{"notes": "Fixed", "_before": lambda d: _box(d, note).click()}]
    window.increment_version()
    assert "Ticking notes needs Review." in window.status_text.text()
    window.settle()
    assert _version(window)["number"] == 2


def test_new_version_without_open_notes_looks_as_before(maya_window, dialogs):
    from tik_manager5_hub.views.send_review import OpenNotes

    dialogs.answers = [{"notes": "Second"}]
    maya_window.increment_version()
    assert dialogs.seen[0].findChild(OpenNotes) is None


def test_the_dcc_menus_own_process_ticks_notes_too(maya_window, jane, dialogs, settings):
    """New Version from the DCC's menu runs without the main window."""
    from tik_manager5_hub.scene_dialogs import SceneDialogs

    (note,) = _notes_on(jane, maya_window, "Foot slides")
    host = SceneDialogs(maya_window.api, settings=settings)
    host.refresh_dcc_state()
    dialogs.answers = [{"notes": "Fixed", "_before": lambda d: _box(d, note).click()}]
    host.run("increment")
    host.background.shutdown()
    jane.refresh()
    assert jane.index.value(note, "resolved") == {"by": host.result["work_version_id"]}


# -- the colour --------------------------------------------------------------------------
def _luminance(colour: str) -> float:
    parts = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


@pytest.mark.parametrize("palette", [theme.DARK, theme.LIGHT], ids=["dark", "light"])
def test_retake_words_can_be_read_on_a_version_row(palette):
    low, high = sorted(_luminance(palette[k]) for k in ("task_retake", "surface"))
    assert (high + 0.05) / (low + 0.05) >= 4.5
