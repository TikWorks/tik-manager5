"""To review in the hub (TM5-200): the versions waiting for the person's review, by day, in
the tree pane beside All and My tasks."""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone
from datetime import time as dt_time

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QFont, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMenu, QStyleOptionViewItem

from tik_manager5.core import records
from tik_manager5.engine import Engine, Principal
from tik_manager5.engine import identity as identity_module
from tik_manager5.engine.settings import UserSettings
from tik_manager5_hub import theme
from tik_manager5_hub.api import HubError
from tik_manager5_hub.views import tree_panel
from tik_manager5_hub.views.display import day_words
from tik_manager5_hub.views.review_queue import by_day
from tik_manager5_hub.views.tree_panel import NODE_ROLE
from tik_manager5_hub.views.works_panel import WorksPanel


@pytest.fixture
def jane(project):
    """Jane Doe sends versions from another machine: her own engine on the same project."""
    root, info = project
    arda = Engine.open(root, Principal("arda", "Arda Kutlu", "user"), host="ws-arda")
    person = arda.create_principal(info["project_id"], "Jane Doe", "user", "")
    return Engine.open(root, Principal(person.id, "Jane Doe", "user"), host="ws-jane")


@pytest.fixture
def opened(window, project):
    window.open_project(str(project[0]))
    window.settle()
    return window


def _latest(engine, work_id, kind="work_version", n=1) -> list[str]:
    """The ids of a work's newest ``n`` versions, the newest first."""
    if kind == "publish_version":
        work_id = engine.children(work_id, "publish")[0].id
    found = engine.children(work_id, kind)
    return [v.id for v in sorted(found, key=lambda v: -v.body["number"])[:n]]


def _send(jane, monkeypatch, version_id, note="", days_ago=0, reviewers=()):
    """Send a version as Jane, ``days_ago`` by her clock."""
    noon = datetime.combine(date.today() - timedelta(days=days_ago), dt_time(12)).astimezone()
    stamp = noon.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    with monkeypatch.context() as clock:
        clock.setattr(records, "utc_now", lambda: stamp)
        return jane.send_to_review(version_id, note, reviewers=reviewers)


@pytest.fixture
def queue(opened, jane, project, monkeypatch) -> dict[str, str]:
    """Four versions Jane sent, on three days, one of them a publish version."""
    info = project[1]
    model, earlier = _latest(jane, info["hero_model_work_id"], n=2)
    anim = _latest(jane, info["anim_work_id"])[0]
    layout = _latest(jane, info["layout_work_id"], "publish_version")[0]
    # On a task here, the person is one Jane can ask.
    task = next(n for n in opened.nodes if n["id"] == info["anim_task_id"])
    assert opened.assign_people([task], [opened.me_id()])
    opened.settle()
    _send(jane, monkeypatch, earlier, "collar", days_ago=5)
    _send(jane, monkeypatch, layout, "cameras", days_ago=1)
    _send(jane, monkeypatch, model, "Look at the collar")
    _send(jane, monkeypatch, anim, "the landing", reviewers=[opened.me_id()])
    opened.refresh()
    opened.settle()
    return {"model": model, "earlier": earlier, "anim": anim, "layout": layout}


def _shown(panel) -> list[tuple[str, list[str]]]:
    """Each day in To review with the ids of the versions under it."""
    out = []
    for i in range(panel.tree.topLevelItemCount()):
        heading = panel.tree.topLevelItem(i)
        rows = [heading.child(j).data(0, NODE_ROLE)["id"] for j in range(heading.childCount())]
        out.append((heading.data(0, NODE_ROLE)["label"], rows))
    return out


def _item(panel, version_id):
    return panel._review_items[version_id]


def _pick(window, version_id):
    """Pick a row as a click does."""
    window.tree_panel.tree.setCurrentItem(_item(window.tree_panel, version_id))
    window.settle()


def _version_shown(window) -> str | None:
    return (window.works_panel.selected_version() or {}).get("id")


# -- who sees it -------------------------------------------------------------------------
@pytest.fixture
def studio_project(tmp_path, monkeypatch, sample_template):
    """A studio, its access mode and John Smith's role as asked; a call opens the project
    as him."""
    from tik_manager5_hub.api import local_api

    login = {"login": "arda"}
    monkeypatch.setattr(identity_module, "os_login", lambda: login["login"])
    folder, jobs = tmp_path / "x_common", tmp_path / "jobs"
    folder.mkdir()
    jobs.mkdir()

    def make(window, mode, role, on_shots=None):
        api = local_api(read_max_age=0.0)
        api.raw("studio.init", folder=str(folder), name="Studio X")
        UserSettings.load().set("general", "studio_folder", str(folder))
        root = api.raw("project.create", parent_folder=str(jobs), name="Show")["project_root"]
        project_id = api.open_project(root)["projects"][0]["id"]
        shots = api.call(
            "create.subproject", parent_id=project_id, name="Shots", subproject_type="sequence"
        )
        john = api.call("principals.create", name="John Smith", logins=["john"])["id"]
        api.call("grants.set_role", principal_id=john, role=role)
        if on_shots:
            api.call("grants.set_role", principal_id=john, role=on_shots, scope_id=shots["id"])
        api.call("settings.set", scope="studio", section="access", key="mode", value=mode)
        api.close_project()
        login["login"] = "john"
        window.open_project(root)
        window.settle()

    return make


@pytest.mark.parametrize("mode", ["guardrails", "enforced"])
def test_to_review_is_hidden_without_review_rights(window, studio_project, mode):
    studio_project(window, mode, "artist")
    assert window.api.call("access.whoami")["role"] == "Artist"
    assert window.tree_panel.mine_button.isVisible()
    assert not window.tree_panel.review_button.isVisible()


def test_to_review_shows_with_review_rights_and_nothing_to_review(window, studio_project):
    studio_project(window, "guardrails", "lead")
    button = window.tree_panel.review_button
    assert button.isVisible() and button.text() == "To review"


def test_to_review_shows_for_a_reviewer_of_one_subproject(window, studio_project):
    studio_project(window, "guardrails", "artist", on_shots="lead")
    assert window.tree_panel.review_button.isVisible()


# -- the list ----------------------------------------------------------------------------
def test_to_review_lists_days_and_rows_in_queue_order(opened, queue):
    panel = opened.tree_panel
    panel.set_mode("review")
    older = day_words(str(date.today() - timedelta(days=5)))
    assert _shown(panel) == [
        ("Today", [queue["anim"], queue["model"]]),  # the one naming the person is first
        ("Yesterday", [queue["layout"]]),
        (older, [queue["earlier"]]),
    ]
    rows = opened.api.call("reviews.queue")["rows"]
    assert [i for _day, ids in _shown(panel) for i in ids] == [r["version_id"] for r in rows]
    assert not panel.buttons_row.isVisible()


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="the time zone cannot be set here")
@pytest.mark.parametrize("zone, near", [("UTC-3", "2026-12-22T21"), ("UTC+8", "2026-12-23T08")])
def test_the_days_are_the_readers_own(monkeypatch, zone, near):
    """Either side of midnight here, which is inside one UTC day: two days, each with its
    rows in the queue's order."""
    rows = [
        {"version_id": "a", "at": f"{near}:10:00.000Z"},
        {"version_id": "b", "at": f"{near[:-2]}{int(near[-2:]) - 1:02d}:50:00.000Z"},
        {"version_id": "c", "at": f"{near}:05:00.000Z"},
    ]
    with monkeypatch.context() as clock:
        clock.setenv("TZ", zone)
        time.tzset()
        try:
            found = by_day(rows, date(2026, 12, 23))
            other_way = by_day(rows[1:], date(2026, 12, 23))
        finally:
            clock.undo()
            time.tzset()
    assert [(day, [r["version_id"] for r in there]) for day, there in found] == [
        ("Today", ["a", "c"]),
        ("Yesterday", ["b"]),
    ]
    assert [day for day, _ in other_way] == ["Today", "Yesterday"]  # the newest day first


def test_day_words():
    today = date(2026, 1, 1)
    assert day_words("2026-01-01", today) == "Today"
    assert day_words("2025-12-31", today) == "Yesterday"
    assert day_words("2025-12-05", today) == "5 Dec 2025"
    assert day_words("2026-01-02", today) == "2 Jan"  # a clock ahead of this machine's
    assert day_words("soon", today) == "soon"


class _Recorder(QPainter):
    """Paints, and keeps every text drawn as ``(text, rect, colour)``."""

    def __init__(self, device):
        super().__init__(device)
        self.drawn: list[tuple[str, QRect, str]] = []

    def drawText(self, rect, flags, text):  # noqa: N802 - Qt's name
        self.drawn.append((text, QRect(rect), self.pen().color().name().lower()))
        super().drawText(rect, flags, text)


def _drawn(panel, version_id, width=600):
    index = panel.tree.indexFromItem(_item(panel, version_id))
    delegate, option = panel.tree.itemDelegate(), QStyleOptionViewItem()
    option.font = panel.tree.font()
    option.rect = QRect(QPoint(0, 0), delegate.sizeHint(option, index))
    option.rect.setWidth(width)
    image = QImage(option.rect.size(), QImage.Format.Format_ARGB32)
    painter = _Recorder(image)
    delegate.paint(painter, option, index)
    painter.end()
    return painter.drawn


def test_a_row_says_what_was_sent_by_whom_and_their_line(opened, queue):
    panel, palette = opened.tree_panel, theme.current()
    panel.set_mode("review")
    text, muted = palette.text.lower(), palette.muted.lower()
    row = opened.api.call("reviews.queue")["rows"][1]
    work = row["work"]
    drawn = _drawn(panel, queue["model"])
    assert [(t, c) for t, _r, c in drawn] == [
        (work, text),
        ("v004", text),
        ("Jane Doe \u00b7 Look at the collar", muted),
    ]
    (_what, at, _), (_number, beside, _), _line = drawn
    assert 0 < beside.left() - at.right() < 20  # the version comes after the name
    assert "publish v001" in [t for t, _r, _c in _drawn(panel, queue["layout"])]
    # Where the name does not fit, its middle goes: the version stays whole beside it.
    # (The row is made too narrow by two fifths of the name, whatever this machine's font.)
    narrow = beside.right() + 7 - at.width() * 2 // 5
    (what, at, _), (number, beside, _), _line = _drawn(panel, queue["model"], width=narrow)
    assert "\u2026" in what[1:-1] and (what[0], what[-1]) == (work[0], work[-1])
    assert number == "v004" and not at.intersects(beside) and beside.right() < narrow
    # Where it is in the project is in the tooltip.
    tip = _item(panel, queue["model"]).toolTip(0).splitlines()
    assert tip == [f"{work}  v004", row["path"], "Jane Doe", "Look at the collar"]
    opened.set_density("compact", save=False)
    drawn = _drawn(panel, queue["model"])
    assert [t for t, _r, _c in drawn] == [work, "v004", "\u00b7 Jane Doe"]
    assert len({(r.top(), r.height()) for _t, r, _c in drawn}) == 1


def test_count_is_plain_grey_and_hidden_at_zero(opened, queue, jane):
    button = opened.tree_panel.review_button
    assert button.text() == "To review  4"
    # Subpixel text has coloured edges on a screen set up for it: the test is about the paint.
    font = button.font()
    font.setStyleStrategy(QFont.StyleStrategy.NoSubpixelAntialias)
    button.setFont(font)
    for checked in (False, True):
        button.setChecked(checked)
        image = button.grab().toImage()
        for x in range(image.width()):
            for y in range(image.height()):
                colour = image.pixelColor(x, y)
                parts = (colour.red(), colour.green(), colour.blue())
                assert max(parts) - min(parts) <= 2, parts  # greys only
    jane.refresh()
    for version_id in queue.values():
        jane.withdraw_review(version_id)
    opened.refresh()
    opened.settle()
    assert button.isVisible() and button.text() == "To review"
    opened.tree_panel.set_mode("review")
    assert _shown(opened.tree_panel) == [("Nothing to review", [])]


# -- picking a row -----------------------------------------------------------------------
def test_selecting_a_row_selects_the_version(opened, queue, project):
    panel = opened.tree_panel
    panel.set_mode("review")
    _pick(opened, queue["earlier"])  # not the work's newest
    assert opened.works_panel.selected_work()["id"] == project[1]["hero_model_work_id"]
    assert _version_shown(opened) == queue["earlier"]
    assert opened.works_panel.tab == WorksPanel.WORKS
    _pick(opened, queue["layout"])
    assert opened.works_panel.tab == WorksPanel.PUBLISH
    assert _version_shown(opened) == queue["layout"]
    assert panel.mode == "review" and panel.selected_review()["id"] == queue["layout"]


def test_a_refresh_keeps_the_row_and_what_was_picked_beside_it(opened, queue, jane):
    panel = opened.tree_panel
    panel.set_mode("review")
    panel.tree.topLevelItem(2).setExpanded(False)
    _pick(opened, queue["model"])
    opened.works_panel.versions.setCurrentRow(2)  # looks at an older version meanwhile
    opened.settle()
    older = _version_shown(opened)
    assert older != queue["model"]
    jane.refresh()
    jane.withdraw_review(queue["anim"])
    opened.refresh()
    opened.settle()
    assert panel.review_button.text() == "To review  3"
    assert panel.selected_review()["id"] == queue["model"]
    assert _version_shown(opened) == older
    assert [panel.tree.topLevelItem(i).isExpanded() for i in range(3)] == [True, True, False]


def test_withdrawing_in_this_hub_takes_the_row_out(opened, queue):
    panel = opened.tree_panel
    panel.set_mode("review")
    _pick(opened, queue["model"])
    opened.withdraw_review(opened.works_panel.selected_version())
    opened.settle()
    assert panel.review_button.text() == "To review  3"
    assert queue["model"] not in panel._review_items and panel.selected_review() is None


def test_delete_in_to_review_never_means_the_category(opened, queue):
    panel = opened.tree_panel
    panel.set_mode("review")
    opened.activateWindow()
    panel.tree.setFocus()
    assert opened._selected_record() is None or opened._selected_record()[0] != "node"
    _pick(opened, queue["model"])
    what, record = opened._selected_record()
    assert (what, record["id"]) == ("version", queue["model"])


def _swap(monkeypatch, window, method, answer):
    """Answer ``method`` with ``answer(real, params)``; every method asked is kept in the
    list returned. ``real()`` asks the engine."""
    transport, asked = window.api._transport, []

    def swapped(name, params):
        asked.append(name)
        if name == method:
            return answer(lambda: transport(name, params), params)
        return transport(name, params)

    monkeypatch.setattr(window.api, "_transport", swapped)
    return asked


def _nothing_shown(window) -> bool:
    return (
        _version_shown(window) is None
        and not window.works_panel._all_versions
        and window._selected_record() is None
    )


@pytest.mark.parametrize("kind", ["work", "publish"])
def test_a_row_of_something_omitted_shows_it(opened, queue, jane, project, kind):
    """TM5-147 hides it from the lists; the version picked is shown all the same."""
    info = project[1]
    version_id = queue["model" if kind == "work" else "layout"]
    work_id = info["hero_model_work_id" if kind == "work" else "layout_work_id"]
    jane.refresh()
    omitted = work_id if kind == "work" else jane.children(work_id, "publish")[0].id
    jane.omit(omitted, "Cut")
    opened.refresh()
    opened.settle()
    assert not opened.tree_panel.show_omitted.isChecked()
    opened.tree_panel.set_mode("review")
    _pick(opened, version_id)
    for _ in range(2):
        assert opened.works_panel.selected_work()["id"] == work_id
        assert _version_shown(opened) == version_id
        opened.refresh(quiet=True)  # and stays
        opened.settle()
    opened.tree_panel.set_mode("all")
    opened.tree_panel.select(opened.works_panel.selected_work()["parent_id"])
    opened.settle()
    assert work_id not in [w["id"] for w in opened.works]


def test_a_row_the_version_filter_hides_clears_the_filter(opened, queue):
    opened.tree_panel.set_mode("review")
    _pick(opened, queue["model"])
    panel = opened.works_panel
    panel.version_filter.setText("v004")
    opened.settle()
    opened.refresh(quiet=True)
    opened.settle()
    assert panel.version_filter.is_active()  # nothing asked for is hidden
    _pick(opened, queue["earlier"])
    assert _version_shown(opened) == queue["earlier"]
    assert not panel.version_filter.is_active()


def test_a_version_not_here_yet_shows_no_other(opened, queue, monkeypatch):
    hidden = {queue["earlier"]}

    def without(real, _params):
        found = real()["work_versions"]
        return {"work_versions": [v for v in found if v["record"]["id"] not in hidden]}

    _swap(monkeypatch, opened, "work_versions.details", without)
    opened.tree_panel.set_mode("review")
    _pick(opened, queue["model"])
    _pick(opened, queue["earlier"])
    where = opened.tree_panel.selected_review()["row"]["work"]
    for _ in range(2):
        assert _nothing_shown(opened)
        assert opened.status_text.text() == f"{where} v003 was deleted or is not synced here yet."
        opened.refresh(quiet=True)
        opened.settle()
    hidden.clear()
    opened.refresh(quiet=True)
    opened.settle()
    assert _version_shown(opened) == queue["earlier"]


def test_a_live_update_during_a_pick_keeps_the_pick(opened, queue, monkeypatch):
    opened.tree_panel.set_mode("review")
    _pick(opened, queue["anim"])
    reveal = opened.reveal

    def overtaken(*args):
        reveal(*args)
        opened.reload()  # before the versions are read

    monkeypatch.setattr(opened, "reveal", overtaken)
    _pick(opened, queue["earlier"])
    assert _version_shown(opened) == queue["earlier"]


@pytest.mark.parametrize("missing", ["work", "category's publish", "versions"])
def test_a_row_whose_work_cannot_be_shown_shows_no_other(
    opened, queue, project, monkeypatch, missing
):
    info = project[1]
    opened.tree_panel.set_mode("review")
    _pick(opened, queue["anim"])
    if missing == "versions":

        def answer(_real, _params):
            raise HubError("The share is gone.", "OSError")

        _swap(monkeypatch, opened, "work_versions.details", answer)
        _pick(opened, queue["model"])
        assert _nothing_shown(opened)
        assert "The share is gone." in opened.status_text.text()
        return
    row = queue["model" if missing == "work" else "layout"]
    work_id = info["hero_model_work_id" if missing == "work" else "layout_work_id"]
    gone = "id" if missing == "work" else "parent_id"
    kind = "work" if missing == "work" else "publish"

    def without(node):
        return not (node["kind"] == kind and node[gone] == work_id)

    opened.nodes = [n for n in opened.nodes if without(n)]
    with monkeypatch.context() as patch:
        _swap(
            patch,
            opened,
            "project.tree",
            lambda real, _p: {"nodes": [n for n in real()["nodes"] if without(n)]},
        )
        _pick(opened, row)
        shown = opened.tree_panel.selected_review()["row"]
        assert shown["version_id"] == row and _nothing_shown(opened)
        text = opened.status_text.text()
        assert text.startswith(shown["work"]) and "not synced here yet" in text
    _pick(opened, queue["anim"])
    _pick(opened, row)  # synced since: read again, it is there
    assert _version_shown(opened) == row


def test_a_failed_second_pick_leaves_nothing_of_the_first(opened, queue, monkeypatch):
    """A refresh after it would else show the work's newest version on the row."""
    opened.tree_panel.set_mode("review")
    _pick(opened, queue["earlier"])
    _pick(opened, queue["anim"])

    def broken(_real, _params):
        raise HubError("The share is gone.", "OSError")

    with monkeypatch.context() as patch:
        _swap(patch, opened, "records.get", broken)
        _pick(opened, queue["earlier"])
    assert _nothing_shown(opened)
    opened.refresh(quiet=True)
    opened.settle()
    assert _nothing_shown(opened) and opened.tree_panel.selected_node() is None


# -- reading the queue -------------------------------------------------------------------
def test_a_queue_that_cannot_be_read_says_so_and_keeps_the_last(opened, queue, monkeypatch):
    panel = opened.tree_panel
    panel.set_mode("review")

    def broken(_real, _params):
        raise HubError("The share is gone.", "OSError")

    with monkeypatch.context() as patch:
        _swap(patch, opened, "reviews.queue", broken)
        opened.refresh(quiet=True)
        opened.settle()
        assert opened.status_text.text() == "Could not read what to review: The share is gone."
        assert panel.review_button.isVisible() and panel.review_button.text() == "To review  4"
        assert set(panel._review_items) == set(queue.values())
        opened.open_project(opened.api.project_root)  # no good read yet: it still says so
        opened.settle()
        assert not panel.review_button.isVisible()
        assert "The share is gone." in opened.status_text.text()
    opened.refresh()
    opened.settle()
    assert panel.review_button.text() == "To review  4"


def test_the_queue_answers_who_may_review(window, studio_project, monkeypatch):
    """Most people never have anything to review: each update costs them that one call."""
    studio_project(window, "guardrails", "artist")
    monkeypatch.setattr("tik_manager5_hub.views.settings_dialog.SettingsDialog.exec", lambda d: 0)
    calls = _swap(monkeypatch, window, "", None)
    for do in (window.refresh, window.reload, window.open_settings):
        calls.clear()
        do()
        window.settle()
        asked = [c for c in calls if c in ("reviews.queue", "access.can", "grants.list")]
        assert asked == ["reviews.queue"], do


def test_access_given_meanwhile_shows_at_the_next_read(opened, monkeypatch):
    answer = {"rows": [], "count": 0, "may_review": False}
    _swap(monkeypatch, opened, "reviews.queue", lambda _real, _params: dict(answer))
    opened.refresh()
    opened.settle()
    assert not opened.tree_panel.review_button.isVisible()
    answer["may_review"] = True
    opened.refresh(quiet=True)
    opened.settle()
    assert opened.tree_panel.review_button.isVisible()


def test_a_sidecar_without_reviews_is_asked_once_and_quietly(opened, monkeypatch):
    """The hub attached to a DCC started before artist review was installed."""
    status = opened.status_text.text()
    opened.tree_panel.set_queue(None)

    def older(_real, _params):
        raise HubError("method not found: reviews.queue", "MethodNotFound")

    asked = _swap(monkeypatch, opened, "reviews.queue", older)
    for _ in range(3):
        opened.refresh(quiet=True)
        opened.settle()
        assert not opened.tree_panel.review_button.isVisible()
        assert opened.status_text.text() == status
    assert asked.count("reviews.queue") == 1


# -- asking for the window ---------------------------------------------------------------
def test_enter_asks_for_the_review_window_with_the_whole_queue(opened, queue, qtbot):
    panel, asked = opened.tree_panel, []
    panel.review_requested.connect(lambda ids, start: asked.append((ids, start)))
    panel.set_mode("review")
    _pick(opened, queue["model"])
    QTest.keyClick(panel.tree, Qt.Key.Key_Return)
    waiting = [queue[k] for k in ("anim", "model", "layout", "earlier")]
    assert asked == [(waiting, queue["model"])]
    review = opened.review_window
    assert review.isVisible() and review.parent() is opened
    assert (review.version_ids, review.version_id) == (waiting, queue["model"])

    item = _item(panel, queue["anim"])
    qtbot.waitUntil(lambda: not panel.tree.visualItemRect(item).isEmpty())
    at = panel.tree.visualItemRect(item).center()
    viewport = panel.tree.viewport()
    QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=at)
    QTest.mouseDClick(viewport, Qt.MouseButton.LeftButton, pos=at)
    opened.settle()
    assert asked[1:] == [(waiting, queue["anim"])]
    # The window that is open moves there.
    assert opened.review_window is review and review.version_id == queue["anim"]


def test_review_all_is_a_days_only_menu_entry(opened, queue, monkeypatch, qtbot):
    panel, menus = opened.tree_panel, []

    class Menu(QMenu):
        def exec(self, *_args):
            menus.append(self)

    monkeypatch.setattr(opened, "_local_enabled", lambda: True)  # it adds to other menus
    monkeypatch.setattr(tree_panel, "QMenu", Menu)
    panel.set_mode("review")
    heading, row = panel.tree.topLevelItem(1), _item(panel, queue["model"])
    qtbot.waitUntil(lambda: not panel.tree.visualItemRect(row).isEmpty())
    for item in (row, heading):
        panel._context_menu(panel.tree.visualItemRect(item).center())
    (menu,) = menus  # a row has none
    assert [a.text() for a in menu.actions()] == ["Review all"]
    menu.actions()[0].trigger()
    review = opened.review_window
    # From that day's first row, and on into the other days.
    assert review.version_ids == [queue[k] for k in ("anim", "model", "layout", "earlier")]
    assert review.version_id == queue["layout"]
    opened.settle()
    said = []
    for left in (3, 2, 1, 0):  # decided one after the other, from any day
        review.approve_button.click()
        opened.settle()
        assert len(panel.queue) == left
        said.append(review.status_text.text())
    assert ["Nothing left to review." in text for text in said] == [False, False, False, True]


def test_the_details_review_button_asks_for_the_window(opened, queue):
    """From To review it is the whole queue at the picked row, as a double-click's."""
    opened.tree_panel.set_mode("review")
    _pick(opened, queue["model"])
    opened.details.review_requested.emit(queue["model"], "note-1")
    review = opened.review_window
    waiting = [queue[k] for k in ("anim", "model", "layout", "earlier")]
    assert (review.version_ids, review.version_id) == (waiting, queue["model"])
    opened.settle()  # the note asked for is not one of its notes: the version shows
    assert review.version_id == queue["model"] and review.note_ids() == []
    review.approve_button.click()
    opened.settle()
    assert review.version_id != queue["model"]  # on to the next one waiting
    assert "Nothing left to review." not in review.status_text.text()


def test_one_version_reviewed_from_the_other_lists_leaves_the_rest(opened, queue):
    """Away from To review the window holds the one version: nothing is said about the
    others, which still wait."""
    assert opened.tree_panel.mode != "review"
    opened.details.review_requested.emit(queue["model"], "")
    review = opened.review_window
    assert (review.version_ids, review.version_id) == ([queue["model"]], queue["model"])
    opened.settle()
    review.approve_button.click()
    opened.settle()
    assert len(opened.tree_panel.queue) == 3 and review.version_id == queue["model"]
    assert "Nothing left to review." not in review.status_text.text()


# -- between the lists -------------------------------------------------------------------
def test_switching_back_to_all_restores_the_open_nodes(opened, queue, project):
    panel, info = opened.tree_panel, project[1]
    panel.select(info["anim_category_id"])
    closed = next(n["id"] for n in opened.nodes if n["label"] == "Assets")
    panel._items[closed].setExpanded(False)
    opened.settle()
    before = panel.expanded_ids()
    assert info["anim_task_id"] in before and closed not in before
    panel.set_mode("review")
    _pick(opened, queue["model"])
    assert panel.expanded_ids() == before  # what the project's layout keeps
    opened.refresh()
    opened.settle()
    panel.set_mode("mine")
    panel.set_mode("review")
    assert panel.selected_review()["id"] == queue["model"]
    opened.settle()
    assert _version_shown(opened) == queue["model"]
    panel.set_mode("all")
    assert panel.expanded_ids() == before and not panel._items[closed].isExpanded()
    assert panel.selected_node()["id"] == info["anim_category_id"]
    assert panel.all_button.isChecked() and panel.buttons_row.isVisible()


def test_opening_a_project_starts_in_all(opened, queue):
    opened.tree_panel.set_mode("review")
    opened.open_project(opened.api.project_root)
    opened.settle()
    panel = opened.tree_panel
    assert panel.mode == "all" and panel._items
    assert panel.review_button.text() == "To review  4"
