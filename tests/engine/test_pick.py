"""The version picker (TM5-168): one stat per version file, the same choices."""

from __future__ import annotations

from pathlib import Path

from tik_manager5.engine.pick import _in_folder, pick_candidates


def test_the_picker_stats_each_version_file_once(engine, shot, handler, monkeypatch):
    versions = [engine.new_work_version(shot["work"].id, handler) for _ in range(3)]
    scenes = {engine.project_root / v.body["scene_path"] for v in versions}
    missing = engine.project_root / versions[0].body["scene_path"]
    missing.unlink()  # left out, as before
    ext = missing.suffix
    statted = []
    real_stat = Path.stat

    def counting(self, *args, **kwargs):
        if self in scenes:
            statted.append(self)
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", counting)
    found = pick_candidates(engine, shot["work"].id, [ext])
    assert [x["number"] for x in found] == [3, 2]
    assert len(statted) == 3  # is_dir then exists read each one twice
    assert pick_candidates(engine, shot["work"].id, [".nope"]) == []
    assert [x["number"] for x in pick_candidates(engine, shot["work"].id)] == [3, 2]


def test_a_bundle_folder_stats_only_until_its_first_matching_file(tmp_path, monkeypatch):
    bundle = tmp_path / "bundle"
    (bundle / "a").mkdir(parents=True)
    (bundle / "a" / "x.EXR").write_text("")
    (bundle / "b.exr").write_text("")
    (bundle / "0.exr").mkdir()  # a folder with the suffix is not a match
    for n in range(20):
        (bundle / f"frame.{n:04d}.txt").write_text("")
    old = sorted(p for p in bundle.rglob("*") if p.is_file() and p.suffix.lower() in (".exr",))
    checked = []
    real_is_file = Path.is_file

    def counting(self):
        checked.append(self)
        return real_is_file(self)

    monkeypatch.setattr(Path, "is_file", counting)
    assert _in_folder(bundle, (".exr",)) == old[0] == bundle / "a" / "x.EXR"
    assert checked == [bundle / "0.exr", bundle / "a" / "x.EXR"]
    assert _in_folder(bundle, (".tr",)) is None
    assert _in_folder(bundle, ()) == bundle


def test_the_picker_offers_live_and_promoted_and_can_leave_work_versions_out(
    engine, shot, tmp_path
):
    data = tmp_path / "body.trw"
    data.write_bytes(b"v1")
    work, wv1, _ = engine.create_work_from_file(shot["category"].id, "body", data, dcc="trigger3")
    first = engine.publish_snapshot(wv1.id, "one", role="weights")
    data.write_bytes(b"v2")
    _work, wv2, _ = engine.create_work_from_file(shot["category"].id, "body", data, dcc="trigger3")
    engine.publish_snapshot(wv2.id, "two", role="weights")
    engine.promote_publish_version(first.id, "approved")
    found = pick_candidates(engine, work.id, [".trw"])
    assert [(c["kind"], c.get("via"), c["number"]) for c in found] == [
        ("publish", "live", 2),
        ("publish", "promoted", 1),
        ("publish_version", None, 2),
        ("publish_version", None, 1),
        ("work_version", None, 2),
        ("work_version", None, 1),
    ]
    publish = engine.publish_of(work.id)
    assert {(c["work_id"], c["publish_id"]) for c in found} == {(work.id, publish.id)}
    assert {c["role"] for c in found if c["kind"] != "work_version"} == {"weights"}
    only = pick_candidates(engine, work.id, [".trw"], published_only=True)
    assert [c["kind"] for c in only] == ["publish"] * 2 + ["publish_version"] * 2
