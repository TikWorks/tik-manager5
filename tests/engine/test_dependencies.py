"""The dependency tree: what a work or publish used, and who uses it (TM5-30)."""

from __future__ import annotations

import pytest

from tik_manager5.engine.errors import WrongKind

from .conftest import FakeSceneHandler


@pytest.fixture
def chain(engine, shot):
    """model -> rig -> two shots (SH010 anim on rig v1, then v2; SH020 anim on rig v1)."""
    assets = engine.create_subproject(shot["project"].id, "Assets", "asset")
    hero = engine.create_subproject(assets.id, "Hero", "character")

    def work(parent, task_name, category, name="main"):
        task = engine.create_task(parent.id, task_name, [category])
        (cat,) = engine.children(task.id, "category")
        return engine.create_work(cat.id, name, "maya")

    def publish(work_record, stamps=()):
        wv = engine.new_work_version(work_record.id, FakeSceneHandler(stamps=list(stamps)))

        def extract(directory):
            (directory / "out.ma").write_text(wv.id)
            return [("source", directory / "out.ma")]

        return wv, engine.publish(wv.id, extract, "source", inputs=list(stamps))

    model = work(hero, "model", "Model")
    rig = work(hero, "rig", "Rig")
    sh020 = engine.create_subproject(shot["seq"].id, "SH020", "shot")
    other = work(sh020, "anim", "Animation")
    _, model_v1 = publish(model)
    _, rig_v1 = publish(rig, [model_v1.id])
    anim_wv1 = engine.new_work_version(shot["work"].id, FakeSceneHandler(stamps=[rig_v1.id]))
    other_wv = engine.new_work_version(other.id, FakeSceneHandler(stamps=[rig_v1.id]))
    _, rig_v2 = publish(rig, [model_v1.id])
    anim_wv2 = engine.new_work_version(shot["work"].id, FakeSceneHandler(stamps=[rig_v2.id]))
    return {
        "model": model,
        "rig": rig,
        "other": other,
        "model_v1": model_v1,
        "rig_v1": rig_v1,
        "rig_v2": rig_v2,
        "anim_wv1": anim_wv1,
        "anim_wv2": anim_wv2,
        "other_wv": other_wv,
    }


def test_up_follows_inputs_through_publishes(engine, chain):
    tree = engine.dependencies(chain["anim_wv1"].id, "up")
    root = tree["root"]
    assert root["kind"] == "work_version" and root["work_name"] == "anim_Animation_main"
    (rig,) = root["children"]
    assert (rig["id"], rig["number"], rig["live_number"]) == (chain["rig_v1"].id, 1, 2)
    assert rig["out_of_date"] and rig["work_name"] == "rig_Rig_main"
    assert rig["path"] == "Assets / Hero / rig"
    (model,) = rig["children"]
    assert model["id"] == chain["model_v1"].id and not model["out_of_date"]
    assert tree["out_of_date"] == 1 and tree["hidden"] == 0

    fresh = engine.dependencies(chain["anim_wv2"].id, "up")
    assert fresh["out_of_date"] == 0


def test_down_groups_consumers_by_work_and_says_who_is_behind(engine, chain):
    tree = engine.dependencies(chain["rig_v2"].id, "down")
    root = tree["root"]
    assert root["kind"] == "publish" and root["live_number"] == 2
    by_name = {(n["path"], n["work_name"]): n for n in root["children"]}
    assert len(by_name) == 2
    sh010 = next(n for n in root["children"] if "SH010" in n["path"])
    sh020 = next(n for n in root["children"] if "SH020" in n["path"])
    # SH010's newest work version moved to rig v2; SH020 is still on v1.
    assert sh010["work_version"]["id"] == chain["anim_wv2"].id
    assert sh010["work_version"]["uses_number"] == 2 and not sh010["out_of_date"]
    assert sh010["current"] and sh010["publish_version"] is None
    assert sh020["work_version"]["uses_number"] == 1 and sh020["out_of_date"]
    assert tree["out_of_date"] == 1


def test_down_follows_through_the_rig_to_the_shots(engine, chain):
    tree = engine.dependencies(chain["model"].id, "down")
    (rig,) = tree["root"]["children"]
    assert rig["work_name"] == "rig_Rig_main"
    assert rig["publish_version"]["uses_number"] == 1
    assert rig["publish_version"]["number"] == 2 and not rig["out_of_date"]
    assert {n["work_id"] for n in rig["children"]} == {
        chain["other"].id,
        engine.index.find(chain["anim_wv1"].id).parent_id,
    }
    shallow = engine.dependencies(chain["model"].id, "down", depth=1)
    assert shallow["root"]["children"][0]["children"] == []


def test_a_cycle_is_marked_not_followed(engine, chain):
    # The model scene references the rig (a bad but possible loop).
    looped = engine.new_work_version(
        chain["model"].id, FakeSceneHandler(stamps=[chain["rig_v2"].id])
    )

    def extract(directory):
        (directory / "out.ma").write_text("loop")
        return [("source", directory / "out.ma")]

    model_v2 = engine.publish(looped.id, extract, "source", inputs=[chain["rig_v2"].id])
    up = engine.dependencies(model_v2.id, "up", depth=20)
    rig = up["root"]["children"][0]
    model = rig["children"][0]
    assert model["id"] == chain["model_v1"].id  # rig v2 used model v1, no loop in up
    down = engine.dependencies(chain["model"].id, "down", depth=20)
    rig = down["root"]["children"][0]
    back = [n for n in rig["children"] if n["work_id"] == chain["model"].id]
    (back,) = back  # model -> rig -> model: shown once, marked, not expanded again
    assert back["repeated"] and back["children"] == []


def test_unknown_inputs_and_wrong_kinds(engine, chain, shot):
    wv = engine.new_work_version(shot["work"].id, FakeSceneHandler(stamps=["0" * 26]))
    tree = engine.dependencies(wv.id, "up")
    ((unknown,),) = [tree["root"]["children"]]
    assert unknown["kind"] == "unknown" and not unknown["known"]
    with pytest.raises(WrongKind):
        engine.dependencies(shot["work"].id, "up")
    with pytest.raises(WrongKind):
        engine.dependencies(shot["task"].id, "down")
    with pytest.raises(ValueError):
        engine.dependencies(wv.id, "sideways")
    empty = engine.dependencies(shot["work"].id, "down")
    assert empty["root"]["kind"] == "publish" and empty["root"]["children"] == []


def test_records_the_user_cannot_read_are_left_out_and_counted(engine, chain, monkeypatch):
    from tik_manager5.core.errors import PermissionDenied

    real = engine.authorize
    secret = chain["other_wv"].id

    def authorize(action, target_id):
        if target_id == secret:
            raise PermissionDenied("no")
        real(action, target_id)

    monkeypatch.setattr(engine, "authorize", authorize)
    tree = engine.dependencies(chain["rig_v1"].id, "down")
    assert [n["work_id"] for n in tree["root"]["children"]] == [chain["anim_wv1"].parent_id]
    assert tree["hidden"] == 1


def test_a_work_version_brought_in_is_an_unsafe_input(engine, chain, shot):
    rig_wv = engine.index.work_versions(chain["rig"].id)[0]  # rig v1, not the newest
    lighting = engine.new_work_version(shot["work"].id, FakeSceneHandler(stamps=[rig_wv.id]))
    up = engine.dependencies(lighting.id, "up")
    (node,) = up["root"]["children"]
    assert node["kind"] == "work_version" and node["unsafe"] and node["out_of_date"]
    assert (node["number"], node["live_number"]) == (1, 2)
    stale = engine.out_of_date(lighting.id)
    assert [s.input.id for s in stale] == [rig_wv.id]

    down = engine.dependencies(chain["rig"].id, "down")
    sh010 = next(n for n in down["root"]["children"] if n["work_id"] == shot["work"].id)
    assert sh010["unsafe"] and sh010["work_version"]["uses_kind"] == "work_version"
    assert sh010["work_version"]["id"] == lighting.id and sh010["out_of_date"]


def _count_reads(engine, monkeypatch):
    """Count index refreshes and pointer reads of ``engine``."""
    calls = {"refresh": 0, "pointers": []}
    refresh, read_pointer = engine.ctx.index.refresh, engine.ctx.store.read_pointer

    def counted_refresh(*args, **kwargs):
        calls["refresh"] += 1
        return refresh(*args, **kwargs)

    def counted_read_pointer(name):
        calls["pointers"].append(name)
        return read_pointer(name)

    monkeypatch.setattr(engine.ctx.index, "refresh", counted_refresh)
    monkeypatch.setattr(engine.ctx.store, "read_pointer", counted_read_pointer)
    return calls


def test_out_of_date_reads_each_publish_once(engine, make_engine, chain, monkeypatch):
    stamps = [chain["rig_v1"].id, chain["rig_v2"].id, chain["model_v1"].id]
    wv = engine.new_work_version(chain["anim_wv1"].parent_id, FakeSceneHandler(stamps=stamps))
    calls = _count_reads(engine, monkeypatch)
    stale = engine.out_of_date(wv.id)
    assert [(s.input.id, s.current.id) for s in stale] == [(chain["rig_v1"].id, chain["rig_v2"].id)]
    # One refresh and one live pointer read per publish, not one each per input.
    assert calls["refresh"] == 1
    assert sorted(calls["pointers"]) == sorted(
        {f"live/{chain['rig_v1'].parent_id}", f"live/{chain['model_v1'].parent_id}"}
    )

    # A listing shares what it resolved across its rows: the index is not refreshed and
    # no pointer read again.
    calls["refresh"], calls["pointers"] = 0, []
    live: dict = {}
    for _ in range(3):
        assert len(engine.out_of_date(wv.id, live=live)) == 1
    assert calls["refresh"] == 1 and len(calls["pointers"]) == 2

    # Live moved back from another machine: the next call sees it.
    other = make_engine(actor="arda@ws2")
    other.set_live_publish_version(chain["rig_v1"].id)
    stale = engine.out_of_date(wv.id)
    assert [(s.input.id, s.current.id) for s in stale] == [(chain["rig_v2"].id, chain["rig_v1"].id)]


def test_a_tree_refreshes_the_index_once(engine, chain, monkeypatch):
    calls = _count_reads(engine, monkeypatch)
    tree = engine.dependencies(chain["anim_wv1"].id, "up")
    assert tree["out_of_date"] == 1
    assert calls["refresh"] == 1
    calls["refresh"] = 0
    engine.dependencies(chain["rig"].id, "down")
    assert calls["refresh"] == 1
