"""Hub status at a glance (TM5-173): the header's chips, badges in words with one colour
each, and the legend."""

from __future__ import annotations

import pytest
from PySide6.QtGui import QGuiApplication

from tik_manager5_hub.status import (
    BADGES,
    LEGEND,
    TONES,
    badge,
    person_chip,
    relay_chip,
    studio_chip,
    tracker_tone,
)
from tik_manager5_hub.views.works_panel import ITEM_ROLE, WorksPanel


@pytest.fixture
def opened(window, project):
    window.open_project(str(project[0]))
    window.settle()
    return window, project[1]


def _rows(view):
    return [view.item(i).data(ITEM_ROLE) for i in range(view.count())]


def test_every_badge_has_one_tone_and_every_tone_one_meaning():
    assert {tone for _w, tone, _m in BADGES.values()} <= set(TONES)
    assert [row[0] for row in LEGEND] == list(TONES)  # one legend line per tone
    assert badge("not_latest") == ("not latest", "warning", "warning_soft")
    assert badge("inputs_behind", "2 inputs behind")[0] == "2 inputs behind"
    assert badge("live")[1] == "live" and badge("promoted")[1] == "promoted"
    # Gold is promoted only, green live only: nothing else borrows them.
    assert [k for k, (_w, tone, _m) in BADGES.items() if tone == "promoted"] == ["promoted"]
    assert [k for k, (_w, tone, _m) in BADGES.items() if tone == "live"] == ["live"]


def test_chip_words_and_tones():
    assert studio_chip(None)[:2] == ("No studio", "muted")
    assert studio_chip({"folder": "/s/Acme", "exists": True})[:2] == ("Studio Acme", "info")
    assert studio_chip({"folder": "/s/Acme", "exists": False})[1] == "danger"
    fresh = studio_chip({"folder": "/s/Acme", "exists": False, "reachable": True})
    assert fresh[:2] == ("Studio Acme", "info") and "No studio settings" in fresh[2]
    unbound = studio_chip({"folder": "/s/Acme", "exists": True}, {"state": "unbound"})
    assert unbound[:2] == ("Acme: unbound", "warning")
    foreign = studio_chip(
        {"folder": "/s/Acme", "exists": True}, {"state": "foreign", "owner": "Other Co"}
    )
    assert foreign[:2] == ("Belongs to Other Co", "danger")
    assert relay_chip(None)[:2] == ("No relay", "muted")
    assert relay_chip({"state": "connected", "url": "http://r:8765", "message": "ok"})[1] == "live"
    assert relay_chip({"state": "unreachable", "message": "down"})[:2] == (
        "Relay unreachable",
        "danger",
    )
    assert relay_chip({"state": "no_secret"})[1] == "warning"
    assert tracker_tone(None) == "muted" and tracker_tone({"state": "offline"}) == "danger"
    assert tracker_tone({"state": "up_to_date"}) == "live"
    assert person_chip({"id": "arda", "name": "Arda", "type": "user"})[0] == "Arda · user"
    assert person_chip({"id": "arda", "name": "Arda"}, "supervisor")[0] == "Arda · supervisor"


def test_the_header_chips(opened, qtbot):
    window, _info = opened
    chips = window.chips
    assert chips.isVisibleTo(window)
    assert chips["project"].text() == "Demo Show" and chips.tone("project") == "info"
    assert window.api.project_root in chips["project"].toolTip()
    principal = window.api.project["principal"]
    assert chips["person"].text().startswith(principal["name"])
    assert chips["tracker"].text() == "No tracker" and chips.tone("tracker") == "muted"
    qtbot.waitUntil(lambda: window.relay_status is not None, timeout=10000)
    assert chips["relay"].text() == "No relay" and chips.tone("relay") == "muted"
    assert chips["studio"].text() == "No studio"

    # The project chip copies the path; its menu reaches the project's settings.
    assert window.copy_project_path() == window.api.project_root
    assert QGuiApplication.clipboard().text() == window.api.project_root
    menu = window.project_chip_menu()
    texts = [a.text() for a in menu.actions() if a.text()]
    assert texts == ["Copy Path", "Show in Folder", "Project Settings..."]
    box = window.show_relay_status(exec_dialog=False)
    assert box.text() == "No relay" and "tik relay use" in box.informativeText()

    opened_pages = []
    window.open_settings = lambda page="": opened_pages.append(page)
    window.on_chip("tracker")
    window.on_chip("studio")
    window.on_chip("person")
    # One studio chip and one person chip: Settings > Studio (no studio here yet).
    assert opened_pages == ["project/tracker", "studio/studio", "studio/studio"]
    assert chips["studio"] is window.studio_chip and chips["person"] is window.person_chip

    window.close_project()
    # The studio and person chips stay (the user's studio); the project's go.
    assert not chips["project"].isVisibleTo(window)
    assert not window.chips["tracker"].isVisible()


def test_a_studio_folder_shows_on_its_chip(window, project, qtbot, tmp_path):
    studio = tmp_path / "AcmeStudio"
    studio.mkdir()
    window.api.raw(
        "settings.set", scope="user", section="general", key="studio_folder", value=str(studio)
    )
    window.open_project(str(project[0]))
    window.settle()
    # A folder that is not a studio yet names no studio (studios are made on purpose).
    assert window.chips["studio"].text() == "No studio"
    assert window.chips.tone("studio") == "muted"
    made = window.api.raw("studio.init", folder=str(studio), name="AcmeStudio")
    window.studio_chip.load(window.api)
    assert window.chips["studio"].text() == f"AcmeStudio · {made['short_uid']}"
    assert window.chips.tone("studio") == "info"
    assert str(studio) in window.chips["studio"].toolTip()
    pages = []
    window.open_settings = lambda page="": pages.append(page)
    window.on_chip("studio")
    assert pages == ["studio/studio"]


def test_the_chip_refresh_reads_the_studio_and_relay_but_not_settings(
    window, project, qtbot, tmp_path
):
    studio = tmp_path / "AcmeStudio"
    studio.mkdir()
    window.api.raw(
        "settings.set", scope="user", section="general", key="studio_folder", value=str(studio)
    )
    window.open_project(str(project[0]))
    window.settle()
    assert window.chips["studio"].text() == "No studio"
    # Another machine makes the studio: the next refresh shows it.
    made = window.api.raw("studio.init", folder=str(studio), name="AcmeStudio")
    asked = []
    raw = window.api.raw

    def recording(method, **kwargs):
        asked.append(method)
        return raw(method, **kwargs)

    window.api.raw = recording
    window.relay_status = None
    window.refresh_status_chips()
    qtbot.waitUntil(lambda: window.relay_status is not None, timeout=10000)
    assert "settings.get" not in asked
    assert "studio.show" in asked
    assert window.chips["studio"].text() == f"AcmeStudio · {made['short_uid']}"


def test_works_say_whether_they_were_ever_published(opened):
    window, info = opened
    window.reveal(info["hero_model_category_id"])
    window.settle()
    model = next(
        w for w in _rows(window.works_panel.works) if w["id"] == info["hero_model_work_id"]
    )
    assert [b[0] for b in model["badges"]] == ["published"]
    window.reveal(info["anim_category_id"])
    window.settle()
    words = {w["label"]: [b[0] for b in w["badges"]] for w in _rows(window.works_panel.works)}
    assert words["anim_Animation_main"] == ["published"]
    assert words["anim_Animation_blocking"] == ["unpublished"]
    blocking = next(w for w in _rows(window.works_panel.works) if w["label"].endswith("blocking"))
    assert "Nothing was ever published" in blocking["badge_tip"]


def test_not_latest_and_inputs_behind(opened, qtbot):
    window, info = opened
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    qtbot.waitUntil(lambda: bool(window.presence), timeout=10000)
    window.settle()
    rows = {v["number"]: v for v in _rows(window.works_panel.versions)}
    newest = max(rows)
    # Mia has the one before the newest open: she is behind. Anil has the newest.
    assert "not latest" in [b[0] for b in rows[newest - 1]["badges"]]
    assert "not latest" not in [b[0] for b in rows[newest]["badges"]]
    assert "not latest" not in [b[0] for b in rows[1]["badges"]]  # nobody has it open
    index = next(
        i
        for i in range(window.works_panel.versions.count())
        if window.works_panel.versions.item(i).data(ITEM_ROLE)["number"] == newest - 1
    )
    assert "newer version" in window.works_panel.versions.item(index).toolTip()

    # The layout was published with the first model publish, which is no longer live.
    window.works_panel.set_tab(WorksPanel.PUBLISH)
    window.reveal(info["layout_category_id"], info["layout_work_id"], tab=WorksPanel.PUBLISH)
    window.settle()
    version = _rows(window.works_panel.versions)[0]
    assert version["out_of_date"] == 1
    assert ("1 input behind", "warning", "warning_soft") in version["badges"]
    assert "Dependencies" in version["badge_tip"]


def test_the_legend_under_help(opened, qtbot):
    window, _info = opened
    dialog = window.show_legend(exec_dialog=False)
    qtbot.addWidget(dialog)
    assert len(dialog.rows) == len(LEGEND)
    swatch, text = dialog.rows[3]
    assert swatch.text() == "Amber" and swatch.property("role") == "tone-warning"
    assert "not latest" in text.text()


def test_a_dcc_that_must_be_woken_gets_no_periodic_reads(opened, qtbot, monkeypatch):
    """ZBrush runs no Python while idle: each hub request wakes it and stalls it a moment,
    so the chips and the presence beat are not re-read on a timer there."""
    window, _info = opened
    window.live_updates = True
    window._chip_timer.stop()
    monkeypatch.setattr(window.api, "wakes_dcc", True)
    window.refresh_status_chips()
    assert not window._chip_timer.isActive()
    beats = []
    monkeypatch.setattr(window, "_hub_heartbeat", lambda: beats.append(1))
    window._hub_heartbeat_tick()
    assert beats == []
    monkeypatch.setattr(window.api, "wakes_dcc", False)
    window._hub_heartbeat_tick()
    window.refresh_status_chips()
    assert beats == [1] and window._chip_timer.isActive()
    window._chip_timer.stop()


def test_the_chip_refresh_reads_the_studio_and_person_off_the_ui_thread(opened, monkeypatch):
    """studio.show and access.whoami take the project lock, which a DCC holds for a whole
    save: the periodic refresh reads them on the worker, never on the UI thread (TM5-44)."""
    import threading

    window, _info = opened
    real = window.api._transport
    calls = []

    def transport(method, params):
        calls.append((method, threading.current_thread() is threading.main_thread()))
        return real(method, params)

    monkeypatch.setattr(window.api, "_transport", transport)
    window.refresh_status_chips()
    window._chip_timer.stop()
    assert window.settle()
    reads = [each for each in calls if each[0] in ("studio.show", "access.whoami")]
    assert sorted(method for method, _ui in reads) == ["access.whoami", "studio.show"]
    assert not any(on_ui for _method, on_ui in reads)
    assert window.studio_chip.loaded and window.person_chip.loaded
    assert window.person_chip.whoami == real("access.whoami", {"handle": window.api.handle})
