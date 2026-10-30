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
