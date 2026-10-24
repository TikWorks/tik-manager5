"""The version picker (TM5-168): one stat per version file, the same choices."""

from __future__ import annotations

from pathlib import Path

from tik_manager5.engine.pick import pick_candidates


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
