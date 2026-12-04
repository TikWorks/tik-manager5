import threading
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from tik_manager5.core.errors import (
    IncrementVersionRequired,
    PermissionDenied,
    PointerConflict,
    StoreBusy,
)
from tik_manager5.core.paths import current_system
from tik_manager5.engine import Principal, streams
from tik_manager5.engine.errors import DccMismatch
from tik_manager5.engine.work_versions import latest_pointer
from tik_manager5.store.port import ClaimState

from .conftest import ANIL, FakeSceneHandler


def test_new_work_version_happy_path(engine, shot, handler, tmp_path):
    handler.stamps = ["p1", "p1", "p2"]
    v1 = engine.new_work_version(shot["work"].id, handler, notes="first")
    body = v1.body
    assert body["number"] == 1
    assert body["author"] == "arda"
    assert body["derived_from"] is None
    assert (
        body["scene_path"]
        == "SEQ01/SH010/anim/Animation/maya/anim_Animation_main/anim_Animation_main_v001.ma"
    )
    assert body["file_format"] == ".ma"
    assert body["dcc_version"] == "2025"
    assert body["thumbnail"] == (
        "SEQ01/SH010/anim/Animation/maya/thumbnails/anim_Animation_main_v001_thumbnail.jpg"
    )
    assert body["notes"] == "first"
    assert body["inputs"] == ["p1", "p2"]
    assert body["workstation"]
    assert (tmp_path / body["scene_path"]).read_text() == "scene"
    assert v1.parent_id == shot["work"].id

    claims = engine.store.list_claims(shot["work"].id)
    assert [(c.number, c.state, c.record_id) for c in claims] == [(1, ClaimState.RECORDED, v1.id)]
    assert engine.store.read_pointer(latest_pointer(shot["work"].id)).value == v1.id
    events = [e for e in engine.store.read_events() if e.record_id == v1.id]
    assert events[0].type == "record.created"

    v2 = engine.new_work_version(shot["work"].id, handler)
    assert v2.body["number"] == 2
    assert engine.latest_work_version(shot["work"].id).id == v2.id


def test_handler_may_write_another_format(engine, shot):
    handler = FakeSceneHandler(redirect_ext=".mb")
    v = engine.new_work_version(shot["work"].id, handler)
    assert v.body["scene_path"].endswith("anim_Animation_main/anim_Animation_main_v001.mb")
    assert v.body["file_format"] == ".mb"


def test_thumbnail_failure_does_not_fail_save(engine, shot):
    v = engine.new_work_version(shot["work"].id, FakeSceneHandler(thumbnail_ok=False))
    assert v.body["thumbnail"] is None


def test_dcc_mismatch_and_bad_format(engine, shot):
    with pytest.raises(DccMismatch):
        engine.new_work_version(shot["work"].id, FakeSceneHandler(name="houdini"))
    with pytest.raises(ValueError):
        engine.new_work_version(shot["work"].id, FakeSceneHandler(), file_format=".hip")
    assert engine.store.list_claims(shot["work"].id) == []


def test_open_work_version_and_derived_from(engine, shot, handler, tmp_path):
    v1 = engine.new_work_version(shot["work"].id, handler)
    ctx = engine.open_work_version(v1.id)
    assert ctx.abs_path == tmp_path / v1.body["scene_path"]
    assert ctx.number == 1 and ctx.work_id == shot["work"].id
    claims_before = engine.store.list_claims(shot["work"].id)
    assert engine.store.list_claims(shot["work"].id) == claims_before
    v2 = engine.new_work_version(shot["work"].id, handler, derived_from=ctx)
    assert v2.body["derived_from"] == v1.id


def test_concurrent_new_work_version_from_same_work_version(make_engine, shot, tmp_path):
    arda = make_engine()
    v1 = arda.new_work_version(shot["work"].id, FakeSceneHandler())
    anil = make_engine(ANIL)
    engines = {"arda": arda, "anil": anil}
    barrier = threading.Barrier(2)
    results, errors = {}, []

    def run(name):
        eng = engines[name]
        try:
            ctx = eng.open_work_version(v1.id)
            barrier.wait()
            results[name] = eng.new_work_version(
                shot["work"].id, FakeSceneHandler(content=name), derived_from=ctx.work_version_id
            )
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(n,)) for n in engines]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    numbers = sorted(r.body["number"] for r in results.values())
    assert numbers == [2, 3]
    assert {r.body["derived_from"] for r in results.values()} == {v1.id}
    for name, record in results.items():
        assert record.body["author"] == name
        assert (tmp_path / record.body["scene_path"]).read_text() == name
    highest = max(results.values(), key=lambda r: r.body["number"])
    assert arda.store.read_pointer(latest_pointer(shot["work"].id)).value == highest.id


def test_many_concurrent_new_work_versions_get_distinct_numbers(make_engine, shot):
    principals = [Principal(f"user{i}") for i in range(8)]
    engines = [make_engine(p) for p in principals]
    records = []
    lock = threading.Lock()

    def run(eng):
        for _ in range(3):
            r = eng.new_work_version(shot["work"].id, FakeSceneHandler())
            with lock:
                records.append(r)

    threads = [threading.Thread(target=run, args=(e,)) for e in engines]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(r.body["number"] for r in records) == list(range(1, 25))
    pointer = engines[0].store.read_pointer(latest_pointer(shot["work"].id))
    assert pointer.value == max(records, key=lambda r: r.body["number"]).id


def test_save_by_author_overwrites(engine, shot, handler, tmp_path):
    v1 = engine.new_work_version(shot["work"].id, handler)
    before = {r.id for r in engine.store.iter_records("work_version")}
    assert engine.save(v1.id, handler).id == v1.id
    assert (tmp_path / v1.body["scene_path"]).read_text() == "scene (saved)"
    assert {r.id for r in engine.store.iter_records("work_version")} == before


def test_save_refused_for_non_author(make_engine, shot, handler):
    v1 = make_engine().new_work_version(shot["work"].id, handler)
    with pytest.raises(IncrementVersionRequired) as info:
        make_engine(ANIL).save(v1.id, handler)
    assert "arda" in info.value.reason and "increment the version" in info.value.reason


def test_save_refused_for_published_work_version(make_engine, shot, handler):
    arda = make_engine()
    v1 = arda.new_work_version(shot["work"].id, handler)
    # Published from another machine: arda's index learns about it on save().
    other = make_engine(actor="arda@ws2")
    other.publish(v1.id, lambda d: [("main", _touch(d / "a.abc"))], "main")
    with pytest.raises(IncrementVersionRequired) as info:
        arda.save(v1.id, handler)
    assert "published" in info.value.reason
    assert arda.work_versions.is_frozen(v1.id)


def test_dcc_failure_leaves_abandoned_claim_and_number_is_skipped(engine, shot, tmp_path):
    work = shot["work"].id
    engine.new_work_version(work, FakeSceneHandler())
    with pytest.raises(RuntimeError, match="crashed"):
        engine.new_work_version(work, FakeSceneHandler(fail=True))
    claim = engine.store.list_claims(work)[-1]
    assert (claim.number, claim.state) == (2, ClaimState.CLAIMING)
    assert not [r for r in engine.store.iter_records("work_version") if r.body["number"] == 2]
    # Fresh claim, not yet stale and nothing newer recorded: not reported yet.
    assert engine.abandoned_claims(work) == []
    assert [c.number for c in engine.abandoned_claims(work, stale_after=timedelta(0))] == [2]

    v3 = engine.new_work_version(work, FakeSceneHandler())
    assert v3.body["number"] == 3
    abandoned = engine.abandoned_claims()
    assert [(c.number, c.state) for c in abandoned] == [(2, ClaimState.ABANDONED)]
    assert engine.latest_work_version(work).id == v3.id


def test_pointer_only_moves_forward(engine, shot, handler):
    work = shot["work"].id
    v1 = engine.new_work_version(work, handler)
    v2 = engine.new_work_version(work, handler)
    name = latest_pointer(work)
    moved = streams.advance_pointer(engine.store, name, v1.id, 1, engine.work_versions._number_of)
    assert not moved
    assert engine.store.read_pointer(name).value == v2.id


def test_pointer_never_moves_back_from_a_newer_tm5_version(make_engine, backend, shot, handler):
    engine = make_engine()
    work = shot["work"].id
    v1 = engine.new_work_version(work, handler)
    v2 = engine.new_work_version(work, handler)
    backend.records[v2.id]["kind"] = "frobnicator"  # a kind only a newer TM5 knows
    fresh = make_engine()
    name = latest_pointer(work)
    for number_of in (fresh.work_versions._number_of, fresh.publishing._number_of):
        assert not streams.advance_pointer(fresh.store, name, v1.id, 1, number_of)
        assert fresh.store.read_pointer(name).value == v2.id


class _FlakyPointerStore:
    """Delegates to a real store; injects a pointer race or pointer failure."""

    def __init__(self, inner, on_swap):
        self._inner = inner
        self._on_swap = on_swap

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def swap_pointer(self, name, value, expected_revision):
        self._on_swap(self._inner, name, value, expected_revision)
        return self._inner.swap_pointer(name, value, expected_revision)


def test_pointer_race_rereads_and_keeps_higher_number(engine, shot, handler):
    work = shot["work"].id
    v1 = engine.new_work_version(work, handler)
    state = {"raced": False}

    def race(inner, name, value, expected):
        # Before our swap lands, another machine records v3 and moves the pointer.
        if not state["raced"]:
            state["raced"] = True
            other = engine.store  # same backend
            v3 = _fake_work_version(engine, work, 3)
            inner.swap_pointer(name, v3.id, other.read_pointer(name).revision)
            state["v3"] = v3

    engine.ctx.store = _FlakyPointerStore(engine.ctx.store, race)
    v2 = engine.new_work_version(work, handler)
    assert v2.body["number"] == 2
    assert engine.store.read_pointer(latest_pointer(work)).value == state["v3"].id
    assert v1.id != v2.id


def test_pointer_failure_never_fails_the_save(engine, shot, handler):
    def boom(*_):
        raise StoreBusy("share unavailable")

    engine.ctx.store = _FlakyPointerStore(engine.ctx.store, boom)
    v1 = engine.new_work_version(shot["work"].id, handler)
    assert v1.body["number"] == 1
    assert engine.store.read_pointer(latest_pointer(shot["work"].id)) is None
    # latest is recomputed from records when the pointer is missing.
    assert engine.latest_work_version(shot["work"].id).id == v1.id


def test_pointer_conflict_forever_gives_up_quietly(engine, shot, handler):
    def always(inner, name, value, expected):
        raise PointerConflict(name, expected, "someone")

    engine.ctx.store = _FlakyPointerStore(engine.ctx.store, always)
    assert engine.new_work_version(shot["work"].id, handler).body["number"] == 1


def test_new_work_version_requires_permission(make_engine, shot, handler):
    class DenyAll:
        def allows(self, principal, capability, target_id):
            return False

    eng = make_engine(policy=DenyAll())
    with pytest.raises(PermissionDenied):
        eng.new_work_version(shot["work"].id, handler)
    assert eng.store.list_claims(shot["work"].id) == []


def _touch(path: Path) -> Path:
    path.write_text("data")
    return path


def _fake_work_version(engine, work_id, number):
    from tik_manager5.core.records import Record

    token = f"tok-{number}"
    engine.store.claim(work_id, number, token, {"user": "x"})
    rec = Record.new("work_version", work_id, "x", {"number": number, "inputs": []})
    engine.ctx.write(rec)
    engine.store.promote_claim(work_id, number, token, rec.id)
    return rec


def test_context_for_path(engine, make_engine, shot, tmp_path):
    v1 = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    v2 = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    ctx = engine.context_for_path(tmp_path / v2.body["scene_path"])
    assert (ctx.work_version_id, ctx.work_id, ctx.number) == (v2.id, shot["work"].id, 2)
    assert ctx.scene_path == v2.body["scene_path"]
    assert ctx.abs_path == tmp_path / v2.body["scene_path"]
    # Matched case-insensitively, with either separator.
    upper = str(tmp_path / v1.body["scene_path"].upper())
    assert engine.context_for_path(upper).work_version_id == v1.id
    # Outside the project, unknown, and deleted scenes have no context.
    assert engine.context_for_path(tmp_path.parent / "elsewhere.ma") is None
    assert engine.context_for_path(tmp_path / "SEQ01" / "nothing.ma") is None
    engine.annotate(v1.id, "deleted", True)
    assert engine.context_for_path(tmp_path / v1.body["scene_path"]) is None


def test_context_for_path_sees_other_machines(engine, make_engine, shot, tmp_path):
    anil = make_engine(ANIL)
    engine.context_for_path(tmp_path / "warm.ma")  # build the index before Anil saves
    v1 = anil.new_work_version(shot["work"].id, FakeSceneHandler())
    ctx = engine.context_for_path(tmp_path / v1.body["scene_path"])
    assert ctx is not None and ctx.work_version_id == v1.id


def test_work_version_by_scene_path_prefers_exact_case(engine, shot):
    from tik_manager5.core.records import Record
    from tik_manager5.core.scenes import pick_scene_work_version

    def work_version(path, number):
        return Record.new(
            "work_version", shot["work"].id, "arda", {"scene_path": path, "number": number}
        )

    lower, upper = work_version("a/b_v001.ma", 1), work_version("A/B_v001.ma", 2)
    assert pick_scene_work_version("a/b_v001.ma", [upper, lower]) is lower
    assert pick_scene_work_version("A\\B_v001.ma", [lower, upper]) is upper
    assert pick_scene_work_version("x", []) is None


def test_a_work_version_from_a_publish_version_records_it(engine, shot):
    from tik_manager5.engine.errors import WrongKind

    v1 = engine.new_work_version(shot["work"].id, FakeSceneHandler())

    def extract(directory):
        (directory / "scene.ma").write_text("published")
        return [("source", directory / "scene.ma")]

    pv = engine.publish(v1.id, extract, "source")
    again = engine.new_work_version(
        shot["work"].id, FakeSceneHandler(stamps=["x" * 26]), from_publish_version=pv.id
    )
    assert again.body["from_publish_version"] == pv.id
    assert again.body["derived_from"] == v1.id
    assert again.body["inputs"][0] == pv.id
    plain = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    assert "from_publish_version" not in plain.body
    with pytest.raises(WrongKind):
        engine.new_work_version(shot["work"].id, FakeSceneHandler(), from_publish_version=v1.id)


def test_context_for_path_through_path_roots(engine, shot, tmp_path):
    """A scene opened from another mount or another OS's path is still the project's."""
    v1 = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    scene = v1.body["scene_path"]
    elsewhere = f"/mnt/elsewhere/{tmp_path.name}/{scene}"
    on_windows = f"P:\\Projects\\{tmp_path.name}\\{scene}".replace("/", "\\")
    assert engine.context_for_path(elsewhere) is None
    # This machine's OS holds the real folder; the other OS holds the foreign mount.
    if current_system() == "windows":
        engine.set_setting("paths", "windows", f"{tmp_path.parent};P:/Projects")
        engine.set_setting("paths", "linux", "/mnt/elsewhere")
    else:  # linux or darwin (macOS keeps its own roots)
        engine.set_setting("paths", current_system(), f"{tmp_path.parent};/mnt/elsewhere")
        engine.set_setting("paths", "windows", "P:/Projects")
    assert engine.root_map().local == str(tmp_path.parent).replace("\\", "/")
    assert engine.context_for_path(elsewhere).work_version_id == v1.id
    assert engine.context_for_path(on_windows).work_version_id == v1.id
    assert engine.context_for_path("/mnt/elsewhere/other/a.ma") is None


class _AlwaysTaken:
    """A store whose every number is already claimed by someone else."""

    def __init__(self, free_after=None):
        self.calls = 0
        self.free_after = free_after

    def highest_claimed(self, stream_id):
        return self.calls

    def claim(self, stream_id, number, owner_token, info):
        from tik_manager5.core.errors import ClaimCollision

        self.calls += 1
        if self.free_after is not None and self.calls > self.free_after:
            return number
        raise ClaimCollision(stream_id, number)


def test_claim_next_keeps_trying_past_the_attempt_count_while_budget_lasts(monkeypatch):
    monkeypatch.setattr(
        streams, "time", SimpleNamespace(monotonic=lambda: 0.0, sleep=lambda s: None)
    )
    store = _AlwaysTaken(free_after=streams.MAX_CLAIM_ATTEMPTS + 10)
    assert streams.claim_next(store, "s", "tok", "arda", host="h") == store.calls


def test_claim_next_refuses_once_attempts_and_budget_are_spent(monkeypatch):
    clock = iter(range(0, 10_000, 5))
    fake = SimpleNamespace(monotonic=lambda: float(next(clock)), sleep=lambda s: None)
    monkeypatch.setattr(streams, "time", fake)
    store = _AlwaysTaken()
    with pytest.raises(StoreBusy):
        streams.claim_next(store, "s", "tok", "arda", host="h")
    assert store.calls >= streams.MAX_CLAIM_ATTEMPTS


def test_context_for_path_catches_up_at_most_once(engine, shot, tmp_path, monkeypatch):
    """A scene inside the project that is no work version costs one index refresh, and
    none for a caller that just refreshed; a path outside is still tried through roots."""
    refreshes = []
    refresh = engine.ctx.index.refresh
    monkeypatch.setattr(engine.ctx.index, "refresh", lambda: refreshes.append(1) or refresh())
    monkeypatch.setattr(engine, "read_max_age", 60.0)  # settings reads add no refresh
    engine.refresh()
    refreshes.clear()
    assert engine.context_for_path(tmp_path / "SEQ01" / "nothing.ma") is None
    assert len(refreshes) == 1
    refreshes.clear()
    assert engine.context_for_path(tmp_path / "SEQ01" / "nothing.ma", refresh=False) is None
    assert refreshes == []
    # Outside the root as given: the first lookup never reached the index, the retry
    # through the path roots catches it up.
    assert engine.context_for_path(f"/mnt/elsewhere/{tmp_path.name}/x.ma") is None
    assert len(refreshes) == 0  # no path roots set: outside everywhere
    v1 = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    found = engine.context_for_path(tmp_path / v1.body["scene_path"], refresh=False)
    assert found.work_version_id == v1.id


def test_context_for_path_through_path_roots_sees_other_machines(
    engine, make_engine, shot, tmp_path
):
    """The retry through the path roots still catches up when the first lookup did not."""
    if current_system() == "windows":
        engine.set_setting("paths", "windows", str(tmp_path.parent))
        engine.set_setting("paths", "linux", "/mnt/elsewhere")
    else:
        engine.set_setting("paths", current_system(), f"{tmp_path.parent};/mnt/elsewhere")
    engine.context_for_path(tmp_path / "warm.ma")  # build the index before Anil saves
    v1 = make_engine(ANIL).new_work_version(shot["work"].id, FakeSceneHandler())
    found = engine.context_for_path(f"/mnt/elsewhere/{tmp_path.name}/{v1.body['scene_path']}")
    assert found is not None and found.work_version_id == v1.id
