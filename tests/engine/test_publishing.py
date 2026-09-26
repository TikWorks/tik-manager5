import hashlib
import json
from datetime import timedelta
from pathlib import Path

import pytest

from tik.core.errors import RecordNotFound
from tik.engine.errors import PublishError
from tik.engine.publishing import MANIFEST_NAME, live_pointer
from tik.store.port import ClaimState

from .conftest import ANIL, FakeSceneHandler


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
def version(engine, shot):
    return engine.version_up(shot["work"].id, FakeSceneHandler())


def test_prepare_and_commit_publish(engine, shot, version, tmp_path):
    ticket = engine.prepare_publish(version.id, "animCache", "alembic")
    assert ticket.number == 1
    assert ticket.rel_dir == "SEQ01/SH010/anim/animation/publish/animCache/v001"
    assert ticket.directory == tmp_path / ticket.rel_dir and ticket.directory.is_dir()
    (ticket.directory / "cache.abc").write_bytes(b"abc-data")
    (ticket.directory / "sub").mkdir()
    (ticket.directory / "sub" / "preview.mov").write_bytes(b"mov")

    pub = engine.commit_publish(
        ticket,
        [("cache", ticket.directory / "cache.abc"), ("preview", "sub/preview.mov")],
        "cache",
        notes="first",
    )
    body = pub.body
    assert body["number"] == 1 and body["author"] == "arda"
    assert body["work_version_id"] == version.id
    assert body["entry"] == "cache"
    assert body["dcc"] == "maya" and body["dcc_version"] == "2025"
    assert body["elements"] == [
        {
            "role": "cache",
            "path": ticket.rel_dir + "/cache.abc",
            "sha256": hashlib.sha256(b"abc-data").hexdigest(),
            "size": 8,
        },
        {
            "role": "preview",
            "path": ticket.rel_dir + "/sub/preview.mov",
            "sha256": hashlib.sha256(b"mov").hexdigest(),
            "size": 3,
        },
    ]
    product = engine.get(pub.parent_id)
    assert product.kind == "product" and product.parent_id == shot["task"].id
    assert product.body == {"name": "animCache", "product_type": "alembic"}
    assert engine.store.read_pointer(live_pointer(product.id)).value == pub.id
    claim = engine.store.list_claims(product.id)[0]
    assert (claim.state, claim.record_id) == (ClaimState.RECORDED, pub.id)
    events = {e.record_id for e in engine.store.read_events() if e.type == "record.created"}
    assert {pub.id, product.id} <= events

    manifest = json.loads((ticket.directory / MANIFEST_NAME).read_text())
    assert manifest["publish_id"] == pub.id
    assert manifest["product_id"] == product.id
    assert manifest["elements"] == body["elements"]
    assert engine.verify_publish(pub.id) == []


def test_verify_detects_tampering(engine, version):
    pub = engine.publish(version.id, "anim", "alembic", _extract({"main": ("a.abc", b"x")}), "main")
    element = engine.index.get(pub.id).body["elements"][0]
    (engine.project_root / element["path"]).write_bytes(b"changed")
    assert engine.verify_publish(pub.id) == [f"main: {element['path']} does not match its hash"]
    (engine.project_root / element["path"]).unlink()
    assert "missing" in engine.verify_publish(pub.id)[0]


def test_manifest_hash_streams_large_files(engine, version):
    big = b"0123456789abcdef" * 200_000  # 3.2 MB, several chunks
    pub = engine.publish(version.id, "big", "cache", _extract({"main": ("big.bin", big)}), "main")
    assert pub.body["elements"][0]["sha256"] == hashlib.sha256(big).hexdigest()
    assert pub.body["elements"][0]["size"] == len(big)


def test_publish_package_rules(engine, version, tmp_path):
    outside = tmp_path / "outside.abc"
    outside.write_bytes(b"x")
    with pytest.raises(PublishError, match="outside"):
        engine.publish(version.id, "p", "t", [("main", outside)], "main")
    with pytest.raises(PublishError, match="entry role"):
        engine.publish(version.id, "p", "t", _extract({"main": ("a", b"x")}), "cache")
    with pytest.raises(PublishError, match="unique"):
        engine.publish(
            version.id, "p", "t", lambda d: [("m", _w(d / "a")), ("m", _w(d / "b"))], "m"
        )
    with pytest.raises(PublishError, match="does not exist"):
        engine.publish(version.id, "p", "t", [("main", "nothing.abc")], "main")
    with pytest.raises(PublishError, match="reserved"):
        engine.publish(version.id, "p", "t", lambda d: [("m", _w(d / MANIFEST_NAME))], "m")


def test_failed_commit_leaves_abandoned_publish_claim(engine, version):
    with pytest.raises(PublishError):
        engine.publish(version.id, "p", "t", [("main", "nothing.abc")], "main")
    good = engine.publish(version.id, "p", "t", _extract({"main": ("a", b"x")}), "main")
    assert good.body["number"] == 2
    abandoned = engine.publishing.abandoned_claims(engine.principal)
    assert [(c.number, c.state) for c in abandoned] == [(1, ClaimState.ABANDONED)]
    fresh = engine.publishing.abandoned_claims(
        engine.principal, good.parent_id, stale_after=timedelta(days=1)
    )
    assert [c.number for c in fresh] == [1]  # released by publish(), so abandoned at once
    (claim,) = engine.store.list_claims(good.parent_id)[:1]
    assert claim.state == ClaimState.ABANDONED
    assert "PublishError" in claim.extra["abandon_reason"]


def test_abandon_publish_releases_the_claim(engine, version):
    ticket = engine.prepare_publish(version.id, "anim", "alembic")
    claim = engine.abandon_publish(ticket, "alembic extractor crashed")
    assert claim.state == ClaimState.ABANDONED
    assert claim.extra["abandon_reason"] == "alembic extractor crashed"
    # Shown abandoned at once: no stale timeout, no higher number needed.
    listed = engine.publishing.abandoned_claims(
        engine.principal, ticket.product_id, stale_after=timedelta(days=1)
    )
    assert [c.number for c in listed] == [1]
    # The released ticket cannot be committed, and its number is never reused.
    (ticket.directory / "a.abc").write_bytes(b"x")
    from tik.core.errors import ClaimNotOwned

    with pytest.raises(ClaimNotOwned):
        engine.commit_publish(ticket, [("m", "a.abc")], "m")
    again = engine.publish(version.id, "anim", "alembic", _extract({"m": ("a", b"1")}), "m")
    assert again.body["number"] == 2


def test_committed_publish_cannot_be_abandoned(engine, version):
    from tik.core.errors import ClaimAlreadyRecorded

    ticket = engine.prepare_publish(version.id, "anim", "alembic")
    (ticket.directory / "a.abc").write_bytes(b"x")
    engine.commit_publish(ticket, [("m", "a.abc")], "m")
    with pytest.raises(ClaimAlreadyRecorded):
        engine.abandon_publish(ticket)


def test_extractor_exception_releases_the_claim(engine, version):
    def boom(directory):
        raise RuntimeError("no geometry")

    with pytest.raises(RuntimeError):
        engine.publish(version.id, "anim", "alembic", boom, "m")
    product = engine.publishing.find_product(
        engine.get(engine.get(version.parent_id).parent_id).id, "anim"
    )
    (claim,) = engine.store.list_claims(product.id)
    assert claim.state == ClaimState.ABANDONED
    assert claim.extra["abandon_reason"] == "RuntimeError: no geometry"


def test_existing_product_reused_and_type_checked(engine, version):
    a = engine.publish(version.id, "Anim", "alembic", _extract({"m": ("a", b"1")}), "m")
    b = engine.publish(version.id, "anim", "alembic", _extract({"m": ("a", b"2")}), "m")
    assert a.parent_id == b.parent_id and b.body["number"] == 2
    with pytest.raises(PublishError, match="alembic"):
        engine.prepare_publish(version.id, "anim", "usd")


def test_resolve_latest_vs_pinned(engine, version):
    p1 = engine.publish(version.id, "anim", "alembic", _extract({"m": ("a", b"1")}), "m")
    p2 = engine.publish(version.id, "anim", "alembic", _extract({"m": ("a", b"2")}), "m")
    product = p1.parent_id
    assert engine.resolve(product).id == p2.id
    assert engine.resolve(product, pinned_number=1).id == p1.id
    with pytest.raises(RecordNotFound):
        engine.resolve(product, pinned_number=9)
    # A deleted live publish falls back to the highest one still alive.
    engine.annotate(p2.id, "deleted", True)
    assert engine.resolve(product).id == p1.id


def test_resolve_without_pointer_recomputes(engine, version):
    p1 = engine.publish(version.id, "anim", "alembic", _extract({"m": ("a", b"1")}), "m")
    engine.store.backend.pointers.clear()
    assert engine.resolve(p1.parent_id).id == p1.id


def test_published_version_is_frozen(engine, shot, version):
    handler = FakeSceneHandler()
    engine.save(version.id, handler)  # allowed before publishing
    engine.publish(version.id, "anim", "alembic", _extract({"m": ("a", b"1")}), "m")
    from tik.core.errors import VersionUpRequired

    with pytest.raises(VersionUpRequired):
        engine.save(version.id, handler)


def test_is_frozen(engine, make_engine, version):
    assert not engine.is_frozen(version.id)
    other = make_engine(ANIL)
    pub = other.publish(version.id, "anim", "alembic", _extract({"m": ("a", b"1")}), "m")
    engine.refresh()
    assert engine.is_frozen(version.id)
    engine.annotate(pub.id, "deleted", True)
    assert engine.is_frozen(version.id)  # a deleted publish still froze it
    assert [p.id for p in engine.index.publishes_of_version(version.id)] == [pub.id]


def test_dependencies_and_out_of_date(make_engine, shot, tmp_path):
    engine = make_engine()
    # Upstream: a rig task publishes rig v1 and v2.
    rig_task = engine.create_task(shot["shot"].id, "rig", "rigging")
    rig_work = engine.create_work(rig_task.id, "main", "maya")
    rig_v = engine.version_up(rig_work.id, FakeSceneHandler())
    rig1 = engine.publish(rig_v.id, "rig", "maya_rig", _extract({"m": ("r.ma", b"1")}), "m")

    # Downstream animation loads rig v1.
    anim_v = engine.version_up(shot["work"].id, FakeSceneHandler(stamps=[rig1.id]))
    anim_pub = engine.publish(anim_v.id, "cache", "alembic", _extract({"m": ("c", b"c")}), "m")
    assert anim_pub.body["inputs"] == [rig1.id]  # defaults to the version's inputs

    assert {r.id for r in engine.consumers_of(rig1.id)} == {anim_v.id, anim_pub.id}
    assert [r.id for r in engine.inputs_of(anim_v.id)] == [rig1.id]
    assert engine.out_of_date(anim_v.id) == []

    rig2 = engine.publish(rig_v.id, "rig", "maya_rig", _extract({"m": ("r.ma", b"2")}), "m")
    stale = engine.out_of_date(anim_v.id)
    assert [(s.input.id, s.current.id) for s in stale] == [(rig1.id, rig2.id)]
    assert [s.input.id for s in engine.out_of_date(anim_pub.id)] == [rig1.id]

    # Explicit inputs override the version's.
    pinned = engine.publish(
        anim_v.id, "cache", "alembic", _extract({"m": ("c", b"d")}), "m", inputs=[rig2.id]
    )
    assert engine.out_of_date(pinned.id) == []
    assert engine.consumers_of(rig2.id)[0].id == pinned.id


def test_consumers_seen_across_machines(make_engine, shot):
    arda = make_engine()
    other = make_engine(actor="arda@ws2")
    v = arda.version_up(shot["work"].id, FakeSceneHandler())
    pub = arda.publish(v.id, "anim", "alembic", _extract({"m": ("a", b"1")}), "m")
    consumer = other.version_up(shot["work"].id, FakeSceneHandler(stamps=[pub.id]))
    assert [r.id for r in arda.consumers_of(pub.id)] == [consumer.id]


def _w(path):
    path.write_bytes(b"x")
    return path


def test_publish_with_relative_project_root(backend, tmp_path, monkeypatch):
    from tik.engine import Engine, actor_for
    from tik.store.memory import MemoryStore

    from .conftest import ARDA

    monkeypatch.chdir(tmp_path)
    engine = Engine(MemoryStore(actor_for(ARDA, "ws"), backend), Path("proj"), ARDA)
    assert engine.project_root == tmp_path / "proj"
    project = engine.create_project("Demo")
    task = engine.create_task(project.id, "anim", "animation")
    work = engine.create_work(task.id, "main", "maya")
    version = engine.version_up(work.id, FakeSceneHandler())
    publish = engine.publish(
        version.id, "animCache", "alembic", _extract({"cache": ("cache.abc", b"abc")}), "cache"
    )
    assert publish.body["number"] == 1
