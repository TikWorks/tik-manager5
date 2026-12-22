import hashlib
import json
import threading
from datetime import timedelta
from pathlib import Path

import pytest

from tik_manager5.core.errors import RecordNotFound
from tik_manager5.engine import streams
from tik_manager5.engine.errors import PublishError
from tik_manager5.engine.protect import unprotect
from tik_manager5.engine.publishing import (
    MANIFEST_NAME,
    live_pointer,
    promoted_pointer,
    publish_id_for,
)
from tik_manager5.store.port import ClaimState

from .conftest import ADAM, FakeSceneHandler

PUBLISH_DIR = "SEQ01/SH010/anim/Animation/maya/publish/anim_Animation_main"


def _abandoned(engine, publish_id, **kwargs):
    """The publish's abandoned claims, as ``tik info`` and ``tik verify`` list them."""
    engine.refresh()
    versions = engine.index.publish_versions(publish_id, include_deleted=True)
    recorded = {int(p.body["number"]) for p in versions}
    return streams.abandoned_claims(engine.store, publish_id, recorded, **kwargs)


def _extract(files):
    """An extractor writing ``{role: (name, content)}`` into the package directory."""

    def run(directory):
        out = []
        for role, (name, content) in files.items():
            path = directory / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            out.append((role, path))
        return out

    return run


@pytest.fixture
def work_version(engine, shot):
    return engine.new_work_version(shot["work"].id, FakeSceneHandler())


def test_prepare_and_commit_publish(engine, shot, work_version, tmp_path):
    assert engine.publish_of(shot["work"].id) is None
    ticket = engine.prepare_publish(work_version.id)
    assert ticket.number == 1
    assert ticket.rel_dir == PUBLISH_DIR + "/v001"
    assert ticket.directory == tmp_path / ticket.rel_dir and ticket.directory.is_dir()
    (ticket.directory / "cache.abc").write_bytes(b"abc-data")
    (ticket.directory / "sub").mkdir()
    (ticket.directory / "sub" / "preview.mov").write_bytes(b"mov")

    pv = engine.commit_publish(
        ticket,
        [("cache", ticket.directory / "cache.abc"), ("preview", "sub/preview.mov")],
        "cache",
        notes="first",
    )
    assert pv.kind == "publish_version"
    body = pv.body
    assert body["number"] == 1 and body["author"] == "arda"
    assert body["work_version_id"] == work_version.id
    assert body["entry"] == "cache"
    assert body["dcc"] == "maya" and body["dcc_version"] == "2025"
    assert body["elements"] == [
        {
            "role": "cache",
            "path": ticket.rel_dir + "/cache.abc",
            "sha256": hashlib.sha256(b"abc-data").hexdigest(),
            "size": 8,
            "extension": ".abc",
        },
        {
            "role": "preview",
            "path": ticket.rel_dir + "/sub/preview.mov",
            "sha256": hashlib.sha256(b"mov").hexdigest(),
            "size": 3,
            "preview": True,
            "extension": ".mov",
        },
    ]
    assert body["previews"] == ["preview"]
    # The work's one publish: created on the first publish, named after the work.
    publish = engine.get(pv.parent_id)
    assert publish.kind == "publish" and publish.parent_id == shot["work"].id
    assert publish.id == publish_id_for(shot["work"].id) == ticket.publish_id
    assert publish.body == {"name": "anim_Animation_main"}
    assert engine.publish_of(shot["work"].id).id == publish.id
    assert engine.store.read_pointer(live_pointer(publish.id)).value == pv.id
    assert engine.store.read_pointer(promoted_pointer(publish.id)) is None
    claim = engine.store.list_claims(publish.id)[0]
    assert (claim.state, claim.record_id) == (ClaimState.RECORDED, pv.id)
    events = {e.record_id for e in engine.store.read_events() if e.type == "record.created"}
    assert {pv.id, publish.id} <= events

    manifest = json.loads((ticket.directory / MANIFEST_NAME).read_text())
    assert manifest["publish_version_id"] == pv.id
    assert manifest["publish_id"] == publish.id
    assert manifest["publish_name"] == "anim_Animation_main"
    assert manifest["elements"] == body["elements"]
    assert engine.verify_publish_version(pv.id) == []


def test_verify_detects_tampering(engine, work_version):
    pub = engine.publish(work_version.id, _extract({"main": ("a.abc", b"x")}), "main")
    element = engine.index.get(pub.id).body["elements"][0]
    unprotect(engine.project_root / element["path"])  # read-only (TM5-125)
    (engine.project_root / element["path"]).write_bytes(b"changed")
    assert engine.verify_publish_version(pub.id) == [
        f"main: {element['path']} does not match its hash"
    ]
    (engine.project_root / element["path"]).unlink()
    assert "missing" in engine.verify_publish_version(pub.id)[0]


def test_manifest_hash_streams_large_files(engine, work_version):
    big = b"0123456789abcdef" * 200_000  # 3.2 MB, several chunks
    pub = engine.publish(work_version.id, _extract({"main": ("big.bin", big)}), "main")
    assert pub.body["elements"][0]["sha256"] == hashlib.sha256(big).hexdigest()
    assert pub.body["elements"][0]["size"] == len(big)


def test_publish_package_rules(engine, work_version, tmp_path):
    outside = tmp_path / "outside.abc"
    outside.write_bytes(b"x")
    with pytest.raises(PublishError, match="outside"):
        engine.publish(work_version.id, [("main", outside)], "main")
    with pytest.raises(PublishError, match="entry role"):
        engine.publish(work_version.id, _extract({"main": ("a", b"x")}), "cache")
    with pytest.raises(PublishError, match="unique"):
        engine.publish(work_version.id, lambda d: [("m", _w(d / "a")), ("m", _w(d / "b"))], "m")
    with pytest.raises(PublishError, match="does not exist"):
        engine.publish(work_version.id, [("main", "nothing.abc")], "main")
    with pytest.raises(PublishError, match="reserved"):
        engine.publish(work_version.id, lambda d: [("m", _w(d / MANIFEST_NAME))], "m")


def test_failed_commit_leaves_abandoned_publish_claim(engine, work_version):
    with pytest.raises(PublishError):
        engine.publish(work_version.id, [("main", "nothing.abc")], "main")
    good = engine.publish(work_version.id, _extract({"main": ("a", b"x")}), "main")
    assert good.body["number"] == 2
    abandoned = _abandoned(engine, good.parent_id, stale_after=timedelta(hours=1))
    assert [(c.number, c.state) for c in abandoned] == [(1, ClaimState.ABANDONED)]
    fresh = _abandoned(engine, good.parent_id, stale_after=timedelta(days=1))
    assert [c.number for c in fresh] == [1]  # released by publish(), so abandoned at once
    (claim,) = engine.store.list_claims(good.parent_id)[:1]
    assert claim.state == ClaimState.ABANDONED
    assert "PublishError" in claim.extra["abandon_reason"]


def test_abandon_publish_releases_the_claim(engine, work_version):
    ticket = engine.prepare_publish(work_version.id)
    claim = engine.abandon_publish(ticket, "alembic extractor crashed")
    assert claim.state == ClaimState.ABANDONED
    assert claim.extra["abandon_reason"] == "alembic extractor crashed"
    # Shown abandoned at once: no stale timeout, no higher number needed.
    listed = _abandoned(engine, ticket.publish_id, stale_after=timedelta(days=1))
    assert [c.number for c in listed] == [1]
    # The released ticket cannot be committed, and its number is never reused.
    (ticket.directory / "a.abc").write_bytes(b"x")
    from tik_manager5.core.errors import ClaimNotOwned

    with pytest.raises(ClaimNotOwned):
        engine.commit_publish(ticket, [("m", "a.abc")], "m")
    again = engine.publish(work_version.id, _extract({"m": ("a", b"1")}), "m")
    assert again.body["number"] == 2


def test_committed_publish_cannot_be_abandoned(engine, work_version):
    from tik_manager5.core.errors import ClaimAlreadyRecorded

    ticket = engine.prepare_publish(work_version.id)
    (ticket.directory / "a.abc").write_bytes(b"x")
    engine.commit_publish(ticket, [("m", "a.abc")], "m")
    with pytest.raises(ClaimAlreadyRecorded):
        engine.abandon_publish(ticket)


def test_extractor_exception_releases_the_claim(engine, work_version):
    def boom(directory):
        raise RuntimeError("no geometry")

    with pytest.raises(RuntimeError):
        engine.publish(work_version.id, boom, "m")
    publish = engine.publish_of(work_version.parent_id)
    assert publish.id == publish_id_for(work_version.parent_id)
    (claim,) = engine.store.list_claims(publish.id)
    assert claim.state == ClaimState.ABANDONED
    assert claim.extra["abandon_reason"] == "RuntimeError: no geometry"


def test_one_publish_per_work(engine, shot, work_version):
    a = engine.publish(work_version.id, _extract({"m": ("a", b"1")}), "m")
    v2 = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    b = engine.publish(v2.id, _extract({"m": ("a", b"2")}), "m")
    assert a.parent_id == b.parent_id == engine.publish_of(shot["work"].id).id
    assert b.body["number"] == 2
    assert b.body["elements"][0]["path"] == PUBLISH_DIR + "/v002/a"
    assert [r.id for r in engine.store.iter_records("publish")] == [a.parent_id]


def test_concurrent_first_publishes_create_one_publish(make_engine, shot):
    arda = make_engine()
    v1 = arda.new_work_version(shot["work"].id, FakeSceneHandler())
    engines = {"arda": arda, "adam": make_engine(ADAM), "arda2": make_engine(actor="arda@ws2")}
    barrier = threading.Barrier(len(engines))
    results, errors = {}, []

    def run(name):
        eng = engines[name]
        try:
            eng.refresh()
            assert eng.publish_of(shot["work"].id) is None
            barrier.wait()
            results[name] = eng.publish(v1.id, _extract({"m": (name, name.encode())}), "m")
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(n,)) for n in engines]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    publishes = list(arda.store.iter_records("publish"))
    assert len(publishes) == 1
    assert {r.parent_id for r in results.values()} == {publishes[0].id}
    assert sorted(r.body["number"] for r in results.values()) == [1, 2, 3]


def test_deleted_publish_refuses_new_publish_versions(engine, work_version):
    pv = engine.publish(work_version.id, _extract({"m": ("a", b"1")}), "m")
    engine.annotate(pv.parent_id, "deleted", True)
    with pytest.raises(PublishError, match="deleted"):
        engine.prepare_publish(work_version.id)


def test_resolve_latest_vs_pinned(engine, work_version):
    p1 = engine.publish(work_version.id, _extract({"m": ("a", b"1")}), "m")
    p2 = engine.publish(work_version.id, _extract({"m": ("a", b"2")}), "m")
    publish = p1.parent_id
    assert engine.resolve(publish).id == p2.id
    assert engine.resolve(publish, pinned_number=1).id == p1.id
    with pytest.raises(RecordNotFound):
        engine.resolve(publish, pinned_number=9)
    with pytest.raises(ValueError):
        engine.resolve(publish, via="latest")
    # A deleted live publish version falls back to the highest one still alive.
    engine.annotate(p2.id, "deleted", True)
    assert engine.resolve(publish).id == p1.id


def test_resolve_without_refresh_uses_the_index_as_it_is(
    engine, make_engine, work_version, monkeypatch
):
    p1 = engine.publish(work_version.id, _extract({"m": ("a", b"1")}), "m")
    publish = p1.parent_id
    engine.promote_publish_version(p1.id)
    other = make_engine(ADAM)
    other.refresh()
    p2 = engine.publish(work_version.id, _extract({"m": ("a", b"2")}), "m")
    calls = []
    real = other.index.refresh
    monkeypatch.setattr(other.index, "refresh", lambda: calls.append(1) or real())
    # The caller refreshed once: resolving again reads no event log (the pointers still
    # come from the store, so the live one already names p2).
    assert other.resolve(publish, refresh=False).id == p2.id
    assert other.resolve(publish, via="promoted", refresh=False).id == p1.id
    assert other.resolve(publish, 1, refresh=False).id == p1.id
    assert calls == []
    assert other.resolve(publish).id == p2.id  # the default still refreshes
    assert calls == [1]


def test_promote_and_resolve_via_promoted(engine, make_engine, work_version):
    p1 = engine.publish(work_version.id, _extract({"m": ("a", b"1")}), "m")
    p2 = engine.publish(work_version.id, _extract({"m": ("a", b"2")}), "m")
    publish = p1.parent_id
    assert engine.resolve(publish, via="promoted") is None
    assert engine.promote_publish_version(p2.id).id == p2.id
    assert engine.store.read_pointer(promoted_pointer(publish)).value == p2.id
    assert engine.resolve(publish, via="promoted").id == p2.id
    # Promote may go back; live stays on the highest.
    other = make_engine(ADAM)
    other.promote_publish_version(p1.id)
    assert engine.resolve(publish, via="promoted").id == p1.id
    assert engine.resolve(publish).id == p2.id
    assert engine.promote_publish_version(p1.id).id == p1.id  # already promoted: no-op
    # A pinned number wins over via.
    assert engine.resolve(publish, 2, via="promoted").id == p2.id
    # A deleted promoted publish version resolves to nothing and cannot be promoted.
    engine.annotate(p1.id, "deleted", True)
    assert engine.resolve(publish, via="promoted") is None
    with pytest.raises(PublishError, match="deleted"):
        engine.promote_publish_version(p1.id)


def test_resolve_without_pointer_recomputes(engine, work_version):
    p1 = engine.publish(work_version.id, _extract({"m": ("a", b"1")}), "m")
    engine.store.backend.pointers.clear()
    assert engine.resolve(p1.parent_id).id == p1.id


def test_published_work_version_is_frozen(engine, shot, work_version):
    handler = FakeSceneHandler()
    engine.save(work_version.id, handler)  # allowed before publishing
    engine.publish(work_version.id, _extract({"m": ("a", b"1")}), "m")
    from tik_manager5.core.errors import IncrementVersionRequired

    with pytest.raises(IncrementVersionRequired):
        engine.save(work_version.id, handler)


def test_a_published_version_is_saved_over_when_its_publish_holds_the_scene(
    engine, shot, work_version
):
    # Decision 0018: Save never makes a version of its own because of a publish that
    # carries its own copy; what was published does not change.
    handler = FakeSceneHandler(content="approved")
    engine.save(work_version.id, handler)
    published = engine.publish(
        work_version.id, _extract({"source": ("scene.ma", b"the scene")}), "source"
    )
    assert engine.is_published(work_version.id) and not engine.is_frozen(work_version.id)
    handler.content = "next idea"
    assert engine.save(work_version.id, handler).id == work_version.id
    assert not engine.scene_changed(work_version.id)
    assert not engine.is_published(work_version.id)  # what is saved now is not published
    element = engine.project_root / published.body["elements"][0]["path"]
    assert element.read_bytes() == b"the scene"
    # A second publish with no copy of the scene makes that file the only record again.
    engine.publish(work_version.id, _extract({"m": ("a", b"1")}), "m")
    assert engine.is_frozen(work_version.id)


def test_is_frozen(engine, make_engine, work_version):
    assert not engine.is_frozen(work_version.id)
    other = make_engine(ADAM)
    pub = other.publish(work_version.id, _extract({"m": ("a", b"1")}), "m")
    engine.refresh()
    assert engine.is_frozen(work_version.id)
    engine.annotate(pub.id, "deleted", True)
    assert engine.is_frozen(work_version.id)  # a deleted publish version still froze it
    assert [p.id for p in engine.index.publish_versions_of_work_version(work_version.id)] == [
        pub.id
    ]


def test_dependencies_and_out_of_date(make_engine, shot, tmp_path):
    engine = make_engine()
    # Upstream: a rig task publishes rig v1 and v2.
    rig_task = engine.create_task(shot["shot"].id, "rig", ["Rigging"])
    (rig_category,) = engine.children(rig_task.id, "category")
    rig_work = engine.create_work(rig_category.id, "main", "maya")
    rig_v = engine.new_work_version(rig_work.id, FakeSceneHandler())
    rig1 = engine.publish(rig_v.id, _extract({"m": ("r.ma", b"1")}), "m")

    # Downstream animation loads rig v1.
    anim_v = engine.new_work_version(shot["work"].id, FakeSceneHandler(stamps=[rig1.id]))
    anim_pub = engine.publish(anim_v.id, _extract({"m": ("c", b"c")}), "m")
    assert anim_pub.body["inputs"] == [rig1.id]  # defaults to the work version's inputs

    assert {r.id for r in engine.consumers_of(rig1.id)} == {anim_v.id, anim_pub.id}
    assert [r.id for r in engine.inputs_of(anim_v.id)] == [rig1.id]
    assert engine.out_of_date(anim_v.id) == []

    rig2 = engine.publish(rig_v.id, _extract({"m": ("r.ma", b"2")}), "m")
    stale = engine.out_of_date(anim_v.id)
    assert [(s.input.id, s.current.id) for s in stale] == [(rig1.id, rig2.id)]
    assert [s.input.id for s in engine.out_of_date(anim_pub.id)] == [rig1.id]

    # Explicit inputs override the work version's.
    pinned = engine.publish(anim_v.id, _extract({"m": ("c", b"d")}), "m", inputs=[rig2.id])
    assert engine.out_of_date(pinned.id) == []
    assert engine.consumers_of(rig2.id)[0].id == pinned.id


def test_consumers_seen_across_machines(make_engine, shot):
    arda = make_engine()
    other = make_engine(actor="arda@ws2")
    v = arda.new_work_version(shot["work"].id, FakeSceneHandler())
    pub = arda.publish(v.id, _extract({"m": ("a", b"1")}), "m")
    consumer = other.new_work_version(shot["work"].id, FakeSceneHandler(stamps=[pub.id]))
    assert [r.id for r in arda.consumers_of(pub.id)] == [consumer.id]


def _w(path):
    path.write_bytes(b"x")
    return path


def test_publish_with_relative_project_root(backend, tmp_path, monkeypatch):
    from tik_manager5.engine import Engine, actor_for
    from tik_manager5.store.memory import MemoryStore

    from .conftest import ARDA

    monkeypatch.chdir(tmp_path)
    engine = Engine(MemoryStore(actor_for(ARDA, "ws"), backend), Path("proj"), ARDA)
    assert engine.project_root == tmp_path / "proj"
    project = engine.create_project("Demo")
    task = engine.create_task(project.id, "anim", ["Animation"])
    (category,) = engine.children(task.id, "category")
    work = engine.create_work(category.id, "main", "maya")
    work_version = engine.new_work_version(work.id, FakeSceneHandler())
    pv = engine.publish(work_version.id, _extract({"cache": ("cache.abc", b"abc")}), "cache")
    assert pv.body["number"] == 1
    assert engine.verify_publish_version(pv.id) == []


def test_commit_records_workflow_provenance(engine, work_version):
    ticket = engine.prepare_publish(work_version.id)
    (ticket.directory / "cache.abc").write_bytes(b"abc")
    workflow = {
        "name": "anim",
        "version": 2,
        "hash": "sha256:" + "0" * 64,
        "builtin": False,
        "steps": [{"id": "abc", "kind": "extractor", "plugin": "alembic", "version": "3"}],
    }
    pv = engine.commit_publish(ticket, [("cache", "cache.abc")], "cache", workflow=workflow)
    assert pv.body["workflow"] == workflow
    manifest = json.loads((ticket.directory / "manifest.json").read_text())
    assert manifest["workflow"] == workflow
    # Without a workflow the body is as before.
    ticket = engine.prepare_publish(work_version.id)
    (ticket.directory / "cache.abc").write_bytes(b"abc")
    assert "workflow" not in engine.commit_publish(ticket, [("cache", "cache.abc")], "cache").body
    ticket = engine.prepare_publish(work_version.id)
    (ticket.directory / "cache.abc").write_bytes(b"abc")
    with pytest.raises(PublishError, match="needs a name and a hash"):
        engine.commit_publish(ticket, [("cache", "cache.abc")], "cache", workflow={"name": "x"})
