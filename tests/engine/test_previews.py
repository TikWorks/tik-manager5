"""Previews of versions (TM5-152): a new folder per run, hashed and recorded by a write-once
annotation, every run kept, and a purge of the version takes them too."""

from __future__ import annotations

import pytest

from tests.grant_helper import grant
from tik_manager5.core import records
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.engine import GrantPolicy, actor_for
from tik_manager5.engine.purge import plan, purge

from .conftest import ANIL, ARDA, FakeSceneHandler
from .test_publishing import _extract


def _run(engine, version_id, *, movie=True, frames=3, label=""):
    folder = engine.new_preview_folder(version_id)
    elements = []
    if movie:
        (folder / "main.mp4").write_bytes(b"mp4")
        elements.append(("movie", folder / "main.mp4"))
    if frames:
        seq = folder / "frames"
        seq.mkdir()
        for frame in range(1001, 1001 + frames):
            (seq / f"main.{frame}.jpg").write_bytes(b"jpg")
        elements.append(("frames", seq))
    return folder, engine.record_preview(
        version_id, folder, elements, label=label, settings={"resolution": (1920, 1080)}
    )


def test_each_run_gets_its_own_folder_and_record(engine, shot, handler, tmp_path):
    version = engine.new_work_version(shot["work"].id, handler)
    folder, first = _run(engine, version.id, label="blocking")
    rel = folder.relative_to(tmp_path).as_posix()
    assert "/maya/previews/anim_Animation_main_v001/" in f"/{rel}"
    value = first.body["value"]
    assert value["folder"] == rel and value["label"] == "blocking"
    assert value["settings"] == {"resolution": [1920, 1080]} and value["modified"] is False
    assert [f["role"] for f in value["files"]] == ["movie", "frames", "frames", "frames"]
    assert all(len(f["sha256"]) == 64 for f in value["files"])

    second_folder, _ = _run(engine, version.id, movie=False, frames=2)
    assert second_folder != folder and second_folder.parent == folder.parent
    previews = engine.previews_of(version.id)
    assert [p["label"] for p in previews] == ["", "blocking"]  # newest first
    assert previews[0]["movies"] == []
    (sequence,) = previews[0]["sequences"]
    assert sequence["folder"].endswith("/frames") and sequence["name"] == "main"
    assert previews[1]["movies"] == [f"{rel}/main.mp4"]


def test_publish_versions_have_their_own_folder(engine, shot, handler, tmp_path):
    v1 = engine.new_work_version(shot["work"].id, handler)
    publish_version = engine.publish(v1.id, _extract({"main": ("a.abc", b"x")}), "main")
    folder, _ = _run(engine, publish_version.id, frames=0)
    assert folder.parent.name == "anim_Animation_main_v001_publish"
    assert engine.previews_of(publish_version.id)[0]["movies"]


def test_what_is_refused(engine, shot, handler, tmp_path):
    version = engine.new_work_version(shot["work"].id, handler)
    with pytest.raises(ValueError, match="only work versions and publish versions"):
        engine.new_preview_folder(shot["work"].id)
    folder = engine.new_preview_folder(version.id)
    with pytest.raises(ValueError, match="wrote no files"):
        engine.record_preview(version.id, folder, [("movie", folder / "gone.mp4")])
    outside = tmp_path / "elsewhere.mp4"
    outside.write_bytes(b"x")
    with pytest.raises(ValueError, match="is not inside the preview folder"):
        engine.record_preview(version.id, folder, [("movie", outside)])
    with pytest.raises(ValueError, match="written by its own commands"):
        engine.projects.annotate(engine.principal, version.id, "preview", {"files": []})


def test_the_author_or_a_reviewer_records_one(make_engine, shot, tmp_path):
    admin = make_engine()
    project = shot["project"]
    grant(admin, project.id, ANIL.id, project.id, ["write_work_versions"])
    anil = make_engine(ANIL, policy=GrantPolicy(admin.store))
    mine = anil.new_work_version(shot["work"].id, FakeSceneHandler())
    _run(anil, mine.id)
    theirs = admin.new_work_version(shot["work"].id, FakeSceneHandler())
    anil.refresh()
    with pytest.raises(PermissionDenied, match="review"):
        anil.new_preview_folder(theirs.id)
    grant(admin, project.id, ANIL.id, project.id, ["review"])
    _run(anil, theirs.id)


def test_a_purge_takes_the_previews_too(engine, shot, handler, tmp_path):
    version = engine.new_work_version(shot["work"].id, handler)
    folder, record = _run(engine, version.id)
    paths = [f["path"] for f in record.body["value"]["files"]]
    engine.delete_version(version.id)
    (item,) = plan(engine)
    assert set(paths) <= {f.path for f in item.files}
    purge(engine, [item.record_id])
    assert not any((tmp_path / p).exists() for p in paths)


def test_the_newest_preview_is_never_ordered_by_the_clock(
    engine, make_engine, shot, handler, monkeypatch
):
    version = engine.new_work_version(shot["work"].id, handler)
    _, first = _run(engine, version.id, label="first")
    other = make_engine(ARDA, actor=actor_for(ARDA, "other-pc"))
    monkeypatch.setattr(records, "utc_now", lambda: "2000-01-01T00:00:00Z")  # clock behind
    _, second = _run(other, version.id, label="second")
    monkeypatch.undo()
    assert second.created_at < first.created_at
    assert first.id in second.body["supersedes"]
    engine.refresh()
    previews = engine.previews_of(version.id)
    assert [p["annotation_id"] for p in previews] == [second.id, first.id]


def test_a_folder_element_records_what_the_rglob_walk_did(engine, shot, handler, monkeypatch):
    from tik_manager5.engine import publishing

    version = engine.new_work_version(shot["work"].id, handler)
    folder = engine.new_preview_folder(version.id)
    seq = folder / "frames"
    (seq / "nested").mkdir(parents=True)
    for frame in range(1001, 1004):
        (seq / f"main.{frame}.jpg").write_bytes(b"jpg%d" % frame)
    (seq / "nested" / "main.1001.exr").write_bytes(b"exr")
    (seq / ".hidden").write_bytes(b"dot")
    try:
        (seq / "link.jpg").symlink_to(seq / "main.1001.jpg")
        (seq / "broken.jpg").symlink_to(seq / "missing.jpg")
        (seq / "linked_dir").symlink_to(seq / "nested", target_is_directory=True)
    except (OSError, NotImplementedError):
        pass  # no symlinks here
    expected = []
    for single in sorted(seq.rglob("*")):  # the walk this replaced
        if single.is_file():
            sha, size = publishing.hash_file(single)
            expected.append({"path": engine.ctx.rel_path(single), "sha256": sha, "size": size})

    def no_stat(path):
        raise AssertionError(f"{path} was stat'ed before hashing")

    monkeypatch.setattr(publishing, "hash_file", no_stat)  # folder children need no stat
    record = engine.record_preview(version.id, folder, [("frames", seq)])
    files = record.body["value"]["files"]
    assert [{k: f[k] for k in ("path", "sha256", "size")} for f in files] == expected
