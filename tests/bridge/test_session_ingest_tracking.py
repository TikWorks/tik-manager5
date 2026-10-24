"""The DCC session records every ingest through the engine (TM5-175): stamps are evidence,
not the only record, so a merged node or a DCC that cannot stamp loses nothing."""

from __future__ import annotations

import pytest

from tik_bridge.dcc_host import DccHost
from tik_bridge.session import ActionResult

from .test_session_ingest import _publish_model_again, published  # noqa: F401 - fixture


def _tracked(session, work_version_id):
    return {i["id"]: i for i in session.engine.tracked_inputs(work_version_id)}


def test_an_ingest_is_recorded_on_the_open_work_version(published, handler):  # noqa: F811
    session, pv = published
    open_wv = session.context().work_version_id
    assert session.ingest(pv.id, "reference", element="alembic").ok
    note = session.engine.index.value(open_wv, "input." + pv.id)
    assert note == {"state": "in", "route": "dcc.reference", "mode": "reference", "role": "alembic"}
    assert _tracked(session, open_wv)[pv.id]["sources"] == ["ingest"]


def test_a_lost_stamp_keeps_the_input_until_it_is_removed(published, handler):  # noqa: F811
    session, pv = published
    assert session.ingest(pv.id, "import", element="alembic").ok
    handler.stamps.clear()  # the artist merged the imported nodes: the stamp is gone
    saved = session.increment_version("merged").work_version
    assert saved.body["inputs"] == [pv.id] and saved.body["stamps"] is True
    assert saved.body["input_sources"] == {pv.id: ["ingest"]}
    assert _tracked(session, saved.id)[pv.id]["in_scene"] is False
    (entry,) = session.inventory()
    assert entry["in_scene"] is False and entry["nodes"] == [] and entry["tracked"]
    assert entry["number"] == 1 and entry["known"]
    removed = session.remove_input(pv.id)
    assert removed.ok and "No longer tracked" in removed.message
    assert session.inventory() == []
    assert session.increment_version("clean").work_version.body["inputs"] == []


def test_remove_in_the_inventory_is_recorded(published, handler):  # noqa: F811
    session, pv = published
    assert session.ingest(pv.id, "reference", element="alembic").ok
    v2 = session.increment_version("with the model").work_version
    assert v2.body["input_sources"] == {pv.id: ["ingest", "stamp"]}
    assert session.remove_input(pv.id).ok
    assert session.engine.index.value(v2.id, "input." + pv.id)["state"] == "removed"
    assert session.increment_version("without").work_version.body["inputs"] == []


def test_a_dcc_that_cannot_stamp_still_records_what_came_in(
    published,  # noqa: F811
    handler,
    monkeypatch,
):
    session, pv = published
    monkeypatch.setattr(type(handler), "stamps_inputs", False)
    monkeypatch.setattr(handler, "write_input_stamp", lambda *args: None)
    assert session.ingest(pv.id, "import", element="alembic").ok
    assert handler.stamps == {} and handler.read_input_stamps() == []
    saved = session.increment_version("no stamps here").work_version
    assert saved.body["inputs"] == [pv.id] and "stamps" not in saved.body
    (entry,) = session.inventory()
    assert entry["in_scene"] is None and entry["tracked"]


def test_an_untitled_scene_records_its_ingests_when_saved(published, handler, project):  # noqa: F811
    session, pv = published
    handler.scene = None  # File > New in the DCC: no work version is open
    assert session.context() is None
    assert session.ingest(pv.id, "reference", element="alembic").ok
    handler.stamps.clear()
    (entry,) = session.inventory()
    assert entry["publish_version_id"] == pv.id and entry["in_scene"] is False
    result = session.new_work(project["category"].id, "layout", "from scratch")
    assert result.ok, result.message
    assert result.work_version.body["input_sources"] == {pv.id: ["ingest"]}
    assert session._unsaved_inputs == []


def test_a_new_scene_drops_what_the_untitled_scene_before_held(
    published,  # noqa: F811
    handler,
    project,
):
    session, pv = published
    handler.scene = None
    assert session.ingest(pv.id, "reference", element="alembic").ok
    handler.stamps.clear()
    session.scene_replaced()  # File > New, the first scene discarded unsaved
    assert session.inventory() == []
    result = session.new_work(project["category"].id, "layout", "something else")
    assert result.ok, result.message
    assert "input_sources" not in result.work_version.body
    assert result.work_version.body.get("inputs", []) == []


def test_update_records_the_switch(published, handler):  # noqa: F811
    session, pv = published
    assert session.ingest(pv.id, "reference", element="alembic").ok
    v2 = _publish_model_again(session)
    assert session.update_input(pv.id).ok
    open_wv = session.context().work_version_id
    assert set(_tracked(session, open_wv)) == {v2.id}


def test_a_plain_file_that_is_a_publish_element_is_recorded(published, handler, project):  # noqa: F811
    session, pv = published
    abc = next(e for e in pv.body["elements"] if e["role"] == "alembic")
    imported = []
    handler.import_scene = imported.append
    result = session.ingest_file(str(project["engine"].ctx.abs_path(abc["path"])), "import")
    assert result.ok and imported
    assert pv.id in _tracked(session, session.context().work_version_id)
    other = project["root"] / "outside.abc"
    other.write_text("abc")
    assert session.ingest_file(str(other), "import").ok  # the artist's own file: not tracked


def test_a_work_version_brought_in_is_recorded(published, handler):  # noqa: F811
    session, _pv = published
    model_wv = session.model_work_version
    assert session.ingest_work_version(model_wv.id, "reference", accept_unsafe=True).ok
    tracked = _tracked(session, session.context().work_version_id)
    assert tracked[model_wv.id]["kind"] == "work_version"


@pytest.mark.parametrize("mode", ["import", "reference"])
def test_plain_files_come_in_either_way(published, handler, project, mode):  # noqa: F811
    session, pv = published
    calls = []
    monkey = {"import": "import_scene", "reference": "reference_scene"}[mode]
    setattr(handler, monkey, calls.append)
    abc = next(e for e in pv.body["elements"] if e["role"] == "alembic")
    path = str(project["engine"].ctx.abs_path(abc["path"]))
    assert session.ingest_file(path, mode).ok and calls == [path]


def test_an_ingest_reads_the_open_scene_once(published, handler, monkeypatch):  # noqa: F811
    session, pv = published
    engine = session.engine
    open_wv = session.context().work_version_id
    counts = {"refresh": 0, "presence": 0}
    refresh, presence = engine.refresh, engine.store.read_presence

    def counted_refresh():
        counts["refresh"] += 1
        return refresh()

    def counted_presence(*args, **kwargs):
        counts["presence"] += 1
        return presence(*args, **kwargs)

    monkeypatch.setattr(engine, "refresh", counted_refresh)
    monkeypatch.setattr(engine.store, "read_presence", counted_presence)
    assert session.ingest(pv.id, "reference", element="alembic").ok
    assert counts == {"refresh": 2, "presence": 1}  # the element, then the open scene
    assert pv.id in _tracked(session, open_wv)
    counts.update(refresh=0, presence=0)
    assert len(session.inventory()) == 1
    assert counts["refresh"] == 1


def test_an_inventory_of_an_untitled_scene_still_refreshes(published, handler, monkeypatch):  # noqa: F811
    session, pv = published
    handler.scene = None
    assert session.ingest(pv.id, "reference", element="alembic").ok
    calls = []
    refresh = session.engine.refresh
    monkeypatch.setattr(session.engine, "refresh", lambda: calls.append(1) or refresh())
    (entry,) = session.inventory()
    assert entry["publish_version_id"] == pv.id and calls == [1]


def _state_host(session, handler, tmp_path):
    host = DccHost(handler, runtime_dir=str(tmp_path / "rt"))
    host._sessions["h"] = session
    return host


def _count_reads(engine, monkeypatch):
    counts = {"refresh": 0, "presence": 0}
    refresh, presence = engine.refresh, engine.who_has_open

    def counted_refresh():
        counts["refresh"] += 1
        return refresh()

    def counted_presence(*args, **kwargs):
        counts["presence"] += 1
        return presence(*args, **kwargs)

    monkeypatch.setattr(engine, "refresh", counted_refresh)
    monkeypatch.setattr(engine, "who_has_open", counted_presence)
    return counts


def test_the_dcc_state_reads_the_open_scene_once(published, handler, tmp_path, monkeypatch):  # noqa: F811
    """dcc.state ran the inventory's context() and its own: two refreshes and two presence
    reads of the share, on the DCC's main thread, after every save."""
    session, pv = published
    assert session.ingest(pv.id, "reference", element="alembic").ok
    host = _state_host(session, handler, tmp_path)
    expected = host.state("h")
    _publish_model_again(session)  # another version comes out: the badge must see it
    counts = _count_reads(session.engine, monkeypatch)
    state = host.state("h")
    assert counts == {"refresh": 1, "presence": 1}
    assert state["updates"] == 1 and expected["updates"] == 0
    assert state["context"] == expected["context"]
    # The context is not kept past the read: the next one reads the share again.
    session.context()
    assert counts == {"refresh": 2, "presence": 2}


def test_the_dcc_state_of_an_untitled_scene_still_refreshes(
    published,  # noqa: F811
    handler,
    tmp_path,
    monkeypatch,
):
    session, pv = published
    handler.scene = None
    assert session.ingest(pv.id, "reference", element="alembic").ok
    counts = _count_reads(session.engine, monkeypatch)
    state = _state_host(session, handler, tmp_path).state("h")
    assert state["context"] is None and state["updates"] == 0
    assert counts == {"refresh": 1, "presence": 0}


def test_an_ingest_records_on_the_scene_open_when_it_ends(published, handler):  # noqa: F811
    session, pv = published
    known = session._known_context()
    assert known[1] is not None
    handler.scene = None  # File > New after the context was worked out
    result = session._record_ingest(
        ActionResult("reference", True, ""), pv.id, "dcc.reference", known=known
    )
    assert result.ok and result.details == []
    assert pv.id in [i for _k, i in session._unsaved_inputs]
