"""Folder works, delivery provenance, Publish Snapshot and Direct Publish (TM5-107)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tik_manager5.engine.errors import SceneChanged, SourceFileError
from tik_manager5.engine.publishing import hash_file
from tik_manager5.engine.works import FolderCopy


@pytest.fixture
def plates(tmp_path_factory):
    """A vendor delivery: a plate sequence, a nested LUT and a note."""
    folder = tmp_path_factory.mktemp("delivery") / "SH010_plate"
    (folder / "lut").mkdir(parents=True)
    for frame in range(1001, 1005):
        (folder / f"plate.{frame}.exr").write_bytes(b"exr%d" % frame)
    (folder / "lut" / "show.cube").write_text("LUT")
    (folder / "notes.txt").write_text("graded")
    return folder


def test_a_folder_becomes_a_folder_work_version(engine, shot, plates):
    work, wv, created = engine.create_work_from_file(
        shot["category"].id, "plate", plates, notes="From the vendor", vendor="ACME Scans"
    )
    assert created and work.body["dcc"] == "standalone"
    path = engine.project_root / wv.body["scene_path"]
    assert wv.body["scene_path"].endswith("/anim_Animation_plate_v001")
    assert path.is_dir() and (path / "lut" / "show.cube").read_text() == "LUT"
    assert wv.body["folder"] is True and wv.body["file_format"] == ""
    files = wv.body["scene_files"]
    assert sorted(files) == [
        "lut/show.cube",
        "notes.txt",
        "plate.1001.exr",
        "plate.1002.exr",
        "plate.1003.exr",
        "plate.1004.exr",
    ]
    assert files["notes.txt"] == list(hash_file(plates / "notes.txt"))
    assert wv.body["scene_sha256"] == hash_file(path)[0]
    delivery = wv.body["delivery"]
    assert delivery["source_path"] == str(plates) and delivery["vendor"] == "ACME Scans"
    assert delivery["received"].endswith("+00:00")
    assert not engine.scene_changed(wv.id)


def test_a_copy_that_does_not_match_its_source_is_refused(engine, shot, plates, monkeypatch):
    def corrupting(src, dst, *args, **kwargs):
        real(src, dst, *args, **kwargs)
        (Path(dst) / "notes.txt").write_text("bit rot")

    real = shutil.copytree
    monkeypatch.setattr("tik_manager5.engine.works.shutil.copytree", corrupting)
    with pytest.raises(SourceFileError, match=r"does not match it \(sha256\): .*notes.txt"):
        engine.create_work_from_file(shot["category"].id, "plate", plates)


def test_an_image_is_its_own_thumbnail(engine, shot, tmp_path):
    image = tmp_path / "reference.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    _work, wv, _ = engine.create_work_from_file(shot["category"].id, "ref", image)
    thumb = engine.project_root / wv.body["thumbnail"]
    assert thumb.read_bytes() == image.read_bytes()
    assert wv.body["delivery"]["source_path"] == str(image)
    assert "vendor" not in wv.body["delivery"]


def test_a_snapshot_publishes_a_file_as_it_is(engine, shot, tmp_path):
    pdf = tmp_path / "brief.pdf"
    pdf.write_bytes(b"%PDF-1.7 client brief")
    _work, wv, _ = engine.create_work_from_file(shot["category"].id, "brief", pdf, vendor="Client")
    pv = engine.publish_snapshot(wv.id, "Client brief, round 2")
    (element,) = pv.body["elements"]
    assert element["role"] == "snapshot" and element["extension"] == ".pdf"
    assert element["sha256"] == wv.body["scene_sha256"]
    assert pv.body["entry"] == "snapshot" and pv.body["notes"] == "Client brief, round 2"
    assert pv.body["snapshot"]["source"] == wv.body["scene_path"]
    assert pv.body["snapshot"]["delivery"]["vendor"] == "Client"
    assert (engine.project_root / element["path"]).read_bytes() == pdf.read_bytes()


def test_a_snapshot_names_its_element_when_asked(engine, shot, tmp_path):
    data = tmp_path / "body.trw"
    data.write_bytes(b"weights")
    _work, wv, _ = engine.create_work_from_file(shot["category"].id, "body", data, dcc="trigger3")
    pv = engine.publish_snapshot(wv.id, "Body weights", role="weights")
    (element,) = pv.body["elements"]
    assert element["role"] == "weights" and pv.body["entry"] == "weights"
    assert engine.locate(pv.id, "weights").path.read_bytes() == b"weights"
    with pytest.raises(ValueError, match="needs a role"):
        engine.publish_snapshot(wv.id, "Again", role=" ")


def test_a_folder_snapshot_records_its_sequences(engine, shot, plates):
    _work, wv, _ = engine.create_work_from_file(shot["category"].id, "plate", plates)
    pv = engine.publish_snapshot(wv.id, "Plate v1")
    (element,) = pv.body["elements"]
    assert element["bundled"] and element["files"] == 6
    (sequence,) = element["sequences"]
    assert (sequence["pattern"], sequence["first"], sequence["last"]) == (
        "plate.####.exr",
        1001,
        1004,
    )
    assert element["sha256"] == wv.body["scene_sha256"]


def test_a_snapshot_needs_notes_and_an_unchanged_file(engine, shot, tmp_path):
    pdf = tmp_path / "brief.pdf"
    pdf.write_bytes(b"%PDF")
    _work, wv, _ = engine.create_work_from_file(shot["category"].id, "brief", pdf)
    with pytest.raises(ValueError, match="needs notes"):
        engine.publish_snapshot(wv.id, "  ")
    (engine.project_root / wv.body["scene_path"]).write_bytes(b"%PDF edited in place")
    with pytest.raises(SceneChanged):
        engine.publish_snapshot(wv.id, "Brief")
    assert not engine.index.records("publish_version")


def test_direct_publish_makes_the_work_version_and_its_publish(engine, shot, plates):
    work, wv, pv = engine.direct_publish(
        shot["category"].id, "plate", plates, "Plate from ACME", vendor="ACME Scans"
    )
    assert pv.body["work_version_id"] == wv.id and wv.parent_id == work.id
    assert pv.body["snapshot"]["delivery"]["vendor"] == "ACME Scans"
    with pytest.raises(ValueError, match="needs notes"):
        engine.direct_publish(shot["category"].id, "plate2", plates, "")
    names = [w.body["name"] for w in engine.children(shot["category"].id, "work")]
    assert "anim_Animation_plate2" not in names  # nothing was copied


def test_folder_copy_is_a_folder_handler(tmp_path):
    (tmp_path / "a.txt").write_text("a")
    assert FolderCopy(tmp_path, "standalone").folder is True


def test_a_folder_thumbnail_stats_only_image_candidates(tmp_path, monkeypatch):
    from tik_manager5.engine.works import _first_image

    folder = tmp_path / "delivery"
    (folder / "sub").mkdir(parents=True)
    for frame in range(1001, 1051):
        (folder / "sub" / f"plate.{frame}.exr").write_bytes(b"exr")
    (folder / "dir.png").mkdir()
    (folder / "z").mkdir()
    (folder / "z" / "thumb.png").write_bytes(b"png")
    real, stats = Path.is_file, []

    def counting(path):
        stats.append(path)
        return real(path)

    monkeypatch.setattr(Path, "is_file", counting)
    assert _first_image(folder) == folder / "z" / "thumb.png"
    assert stats == [folder, folder / "dir.png", folder / "z" / "thumb.png"]
    shutil.rmtree(folder / "z")
    assert _first_image(folder) is None


def test_copying_in_reads_the_source_once_and_keeps_the_tree(engine, shot, plates, monkeypatch):
    import tik_manager5.engine.works as works

    (plates / "empty").mkdir()
    expected_sha, _size, expected = works.hash_tree(plates)
    hashed = []
    for name in ("hash_file", "hash_tree"):
        real = getattr(works, name)
        monkeypatch.setattr(works, name, lambda p, real=real: hashed.append(Path(p)) or real(p))
    _work, wv, _ = engine.create_work_from_file(shot["category"].id, "plate", plates)
    path = engine.project_root / wv.body["scene_path"]
    assert (path / "empty").is_dir()
    assert wv.body["scene_files"] == expected and wv.body["scene_sha256"] == expected_sha
    stamp = (plates / "notes.txt").stat().st_mtime_ns
    assert (path / "notes.txt").stat().st_mtime_ns == stamp  # copystat, as copytree
    image = plates / "lut" / "show.cube"
    _work, wv, _ = engine.create_work_from_file(shot["category"].id, "lut", image)
    assert wv.body["scene_sha256"] == hash_file(image)[0]
    assert not [p for p in hashed if p in (plates, image)]


def test_a_file_copy_that_does_not_match_its_source_is_refused(engine, shot, tmp_path, monkeypatch):
    import tik_manager5.engine.works as works

    source = tmp_path / "cache.abc"
    source.write_bytes(b"alembic")
    real = works.copy_and_hash_file

    def corrupting(src, dst):
        result = real(src, dst)
        with open(dst, "ab") as handle:
            handle.write(b"!")
        return result

    monkeypatch.setattr(works, "copy_and_hash_file", corrupting)
    with pytest.raises(SourceFileError, match=r"does not match it \(sha256\)"):
        engine.create_work_from_file(shot["category"].id, "cache", source)


def test_copying_a_file_onto_itself_raises_and_keeps_its_bytes(tmp_path):
    from tik_manager5.engine.publishing import copy_and_hash_file

    source = tmp_path / "scene.ma"
    source.write_bytes(b"maya scene")
    targets = [source]
    link = tmp_path / "linked.ma"
    try:
        link.symlink_to(source)
        targets.append(link)
    except OSError:  # Windows without the symlink privilege (Developer Mode off)
        pass
    for target in targets:
        with pytest.raises(shutil.SameFileError):
            copy_and_hash_file(source, target)
    assert source.read_bytes() == b"maya scene"
