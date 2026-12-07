"""LIVE and PROMOTED folders on disk, rewritten from the pointers (TM5-114)."""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path
from unittest import mock

import pytest

from tik_manager5.core import settings
from tik_manager5.core.records import Record
from tik_manager5.engine import publishing
from tik_manager5.engine import stable_paths as sp
from tik_manager5.engine.protect import unprotect, writable_files

from .conftest import FakeSceneHandler


def _publish(engine, shot, number_text, *, validations=None):
    work_version = engine.new_work_version(shot["work"].id, FakeSceneHandler())

    def extract(directory):
        (directory / f"hero_{number_text}.abc").write_text(f"alembic {number_text}")
        (directory / "hero.usd").write_text(f"#usda 1.0 {number_text}")
        return [("cache", directory / f"hero_{number_text}.abc"), ("usd", directory / "hero.usd")]

    return engine.publish(work_version.id, extract, "cache", validations=validations)


def _stable(engine, publish_id, branch="live"):
    return sp.read_stable(engine.publishing.stable_dir(publish_id), branch)


def test_live_and_promoted_folders_by_default(engine, shot):
    pv = _publish(engine, shot, "v001")  # as TM4's default "Active Branches"
    assert _stable(engine, pv.parent_id)["number"] == 1
    engine.promote_publish_version(pv.id)
    assert _stable(engine, pv.parent_id, "promoted")["number"] == 1


def test_no_stable_folders_unless_the_project_asks(engine, shot):
    engine.set_setting("publish", "stable_paths", "none")  # on by default
    pv = _publish(engine, shot, "v001")
    folder = engine.publishing.stable_dir(pv.parent_id)
    assert folder.is_dir() and not (folder / "LIVE").exists()


def test_live_follows_every_move(engine, shot):
    engine.set_setting("publish", "stable_paths", "live")
    v1 = _publish(engine, shot, "v001")
    folder = engine.publishing.stable_dir(v1.parent_id)
    live = folder / "LIVE"
    info = _stable(engine, v1.parent_id)
    assert info["number"] == 1 and info["publish_version_id"] == v1.id
    # The version token goes: downstream scenes reference one name for good.
    assert info["elements"]["cache"]["path"] == "hero.abc"
    assert (live / "hero.abc").read_text() == "alembic v001"
    if info["elements"]["cache"]["via"] == "hardlink":
        assert os.path.samefile(live / "hero.abc", folder / "v001" / "hero_v001.abc")
    # USD: a stub that sublayers the versioned file, nothing copied.
    assert info["elements"]["usd"]["via"] == "usd_sublayer"
    assert "subLayers = [@../v001/hero.usd@]" in (live / "hero.usd").read_text()
    assert not (folder / "PROMOTED").exists()

    v2 = _publish(engine, shot, "v002")
    assert _stable(engine, v1.parent_id)["number"] == 2
    assert (live / "hero.abc").read_text() == "alembic v002"
    engine.set_live_publish_version(v1.id)
    assert _stable(engine, v1.parent_id)["number"] == 1
    assert (live / "hero.abc").read_text() == "alembic v001"
    # Only our own temporary folders came and went.
    assert sorted(p.name for p in folder.iterdir()) == ["LIVE", "v001", "v002"]
    assert v2.body["number"] == 2


def test_promoted_too_and_turning_it_off(engine, shot):
    engine.set_setting("publish", "stable_paths", "live_promoted")
    v1 = _publish(engine, shot, "v001")
    folder = engine.publishing.stable_dir(v1.parent_id)
    assert not (folder / "PROMOTED").exists()  # nothing promoted yet
    engine.promote_publish_version(v1.id)
    assert _stable(engine, v1.parent_id, "promoted")["number"] == 1
    _publish(engine, shot, "v002")
    assert _stable(engine, v1.parent_id, "promoted")["number"] == 1
    assert _stable(engine, v1.parent_id, "live")["number"] == 2

    engine.set_setting("publish", "stable_paths", "none")
    assert engine.publishing.refresh_stable_paths(v1.parent_id) == []
    assert not (folder / "LIVE").exists() and not (folder / "PROMOTED").exists()


def test_a_folder_that_is_not_ours_is_left_alone(engine, shot):
    engine.set_setting("publish", "stable_paths", "none")  # on by default
    v1 = _publish(engine, shot, "v001")
    folder = engine.publishing.stable_dir(v1.parent_id)
    (folder / "LIVE").mkdir()
    (folder / "LIVE" / "notes.txt").write_text("mine")
    engine.publishing.refresh_stable_paths(v1.parent_id)
    assert (folder / "LIVE" / "notes.txt").read_text() == "mine"


def test_without_links_the_files_are_copied(engine, shot, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise OSError("not on this share")

    monkeypatch.setattr(os, "link", refuse)
    monkeypatch.setattr(os, "symlink", refuse)
    engine.set_setting("publish", "stable_paths", "live")
    v1 = _publish(engine, shot, "v001")
    assert _stable(engine, v1.parent_id)["elements"]["cache"]["via"] == "copy"


def test_a_refresh_that_fails_never_fails_the_publish(engine, shot, monkeypatch):
    engine.set_setting("publish", "stable_paths", "live")

    def held_open(*_args, **_kwargs):
        raise PermissionError("hero.abc is open in Maya")

    monkeypatch.setattr(sp, "write_stable_folder", held_open)
    v1 = _publish(engine, shot, "v001")
    assert v1.body["number"] == 1
    problems = engine.publishing.refresh_stable_paths(v1.parent_id)
    assert problems == ["LIVE: hero.abc is open in Maya"]


def _package(tmp_path, files):
    for rel, data in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(data)
    elements = [{"role": role, "path": rel} for rel, role in zip(files, ("fbx", "fbx_lod1"))]
    return Record.new("publish_version", None, "arda", {"number": 3, "elements": elements})


@pytest.mark.parametrize(
    "files",
    [
        {"v003/lod0/hero_v003.fbx": b"LOD0", "v003/lod1/hero_v003.fbx": b"LOD1"},
        {"v003/hero_v003.abc": b"versioned", "v003/hero.abc": b"plain"},
        {"v003/a/Hero.abc": b"upper", "v003/b/hero.abc": b"lower"},
    ],
)
def test_two_elements_with_one_stable_name_never_share_a_file(tmp_path, files):
    record = _package(tmp_path, files)
    info = sp.write_stable_folder(tmp_path, "live", record, lambda p: tmp_path / p)
    for rel, data in files.items():  # the package is never written to
        assert (tmp_path / rel).read_bytes() == data
    paths = [info["elements"][role]["path"] for role in ("fbx", "fbx_lod1")]
    assert len({p.casefold() for p in paths}) == 2
    assert paths[0] == sp.stable_name(paths[0])  # the first keeps its name
    for rel, role in zip(files, ("fbx", "fbx_lod1")):
        assert (tmp_path / "LIVE" / info["elements"][role]["path"]).read_bytes() == files[rel]


def test_a_link_never_writes_over_an_existing_file(tmp_path, monkeypatch):
    source, target = tmp_path / "source.abc", tmp_path / "target.abc"
    source.write_bytes(b"new")
    target.write_bytes(b"published")
    with pytest.raises(FileExistsError):
        sp._link(source, target)
    assert target.read_bytes() == b"published"

    def refuse(*_args, **_kwargs):
        raise OSError("not on this share")

    monkeypatch.setattr(os, "link", refuse)
    monkeypatch.setattr(os, "symlink", refuse)
    fresh = tmp_path / "fresh.abc"
    assert sp._link(source, fresh) == "copy" and fresh.read_bytes() == b"new"


def test_a_failed_swap_puts_the_old_folder_back(engine, shot, monkeypatch):
    engine.set_setting("publish", "stable_paths", "live")
    v1 = _publish(engine, shot, "v001")
    folder = engine.publishing.stable_dir(v1.parent_id)
    real = os.replace

    def held_open(src, dst):
        name = os.path.basename(src)
        if name.startswith(".LIVE.") and ".old." not in name:
            raise PermissionError("held open by the indexer")
        return real(src, dst)

    monkeypatch.setattr(sp.os, "replace", held_open)
    _publish(engine, shot, "v002")
    assert engine.publishing.refresh_stable_paths(v1.parent_id) == [
        "LIVE: held open by the indexer"
    ]
    assert _stable(engine, v1.parent_id)["number"] == 1
    assert (folder / "LIVE" / "hero.abc").read_text() == "alembic v001"
    assert sorted(p.name for p in folder.iterdir()) == ["LIVE", "v001", "v002"]


def test_clean_auto_live_holds_live_on_an_ignored_check(engine, shot):
    engine.set_setting("categories", "Animation", {"type": "shot"})  # no required checks
    engine.set_setting("publish", "auto_live", "clean")
    v1 = _publish(engine, shot, "v001")
    ignored = [
        {
            "plugin": "turtle",
            "state": "failed",
            "ignored": True,
            "reason": "stripped on the farm",
        }
    ]
    v2 = _publish(engine, shot, "v002", validations=ignored)
    assert engine.resolve(v1.parent_id).id == v1.id
    v3 = _publish(engine, shot, "v003", validations=[])
    assert engine.resolve(v1.parent_id).id == v3.id
    assert v2.body["validations"][0]["reason"] == "stripped on the farm"


@pytest.mark.parametrize(
    ("name", "stable"),
    [
        ("hero_v003.abc", "hero.abc"),
        ("hero.v012.abc", "hero.abc"),
        ("hero_v003_cam.abc", "hero_cam.abc"),
        ("hero.abc", "hero.abc"),
        ("v003", "v003"),
        ("preview_v004", "preview"),
    ],
)
def test_stable_name(name, stable):
    assert sp.stable_name(name) == stable


def test_branches_for_is_strict():
    assert sp.branches_for("live") == ("live",)
    assert sp.branches_for("live_promoted") == ("live", "promoted")
    assert sp.branches_for("none") == () and sp.branches_for("False") == ()
    # The setting offers exactly the modes this module knows, and each but "none" has branches.
    assert settings.section("publish").key("stable_paths").choices == sp.MODES
    assert all(sp.branches_for(mode) or mode == "none" for mode in sp.MODES)


def _protected_roots(monkeypatch):
    roots = []
    real = publishing.protect_tree

    def recorded(root):
        roots.append(os.path.abspath(root))
        return real(root)

    monkeypatch.setattr(publishing, "protect_tree", recorded)
    return roots


def test_a_publish_protects_only_its_own_package(engine, shot, monkeypatch):
    engine.set_setting("publish", "stable_paths", "none")  # on by default
    versions = [_publish(engine, shot, f"v00{n}") for n in (1, 2, 3)]
    roots = _protected_roots(monkeypatch)
    v4 = _publish(engine, shot, "v004")
    packages = [str(engine.publishing.package_dir(v)) for v in versions]
    assert str(engine.publishing.package_dir(v4)) in roots
    assert not set(packages) & set(roots)  # the older packages are not walked again


def test_packages_whose_links_were_removed_are_protected_again(engine, shot, monkeypatch):
    engine.set_setting("publish", "stable_paths", "live")
    v1, v2, v3 = (_publish(engine, shot, f"v00{n}") for n in (1, 2, 3))
    if _stable(engine, v1.parent_id)["elements"]["cache"]["via"] != "hardlink":
        pytest.skip("no hard links here")
    real = sp.remove_tree

    def as_windows(folder):
        # Removing a hard link to a read-only file clears the attribute every link shares.
        for path in sorted(folder.rglob("*")):
            if path.is_file() and not path.is_symlink():
                unprotect(path)
        real(folder)

    monkeypatch.setattr(sp, "remove_tree", as_windows)
    roots = _protected_roots(monkeypatch)
    engine.set_live_publish_version(v1.id)  # LIVE held v003
    package = engine.publishing.package_dir
    assert set(roots) == {str(package(v3))}  # v001's links were only added
    assert all(writable_files(package(v)) == [] for v in (v1, v2, v3))

    roots.clear()
    engine.set_setting("publish", "stable_paths", "none")
    assert engine.publishing.refresh_stable_paths(v1.parent_id) == []
    assert roots == [str(package(v1))]
    assert all(writable_files(package(v)) == [] for v in (v1, v2, v3))


def test_a_live_publish_walks_its_own_package_once(engine, shot, monkeypatch):
    engine.set_setting("publish", "stable_paths", "live")
    v1 = _publish(engine, shot, "v001")
    roots = _protected_roots(monkeypatch)
    v2 = _publish(engine, shot, "v002")
    package = engine.publishing.package_dir
    assert sorted(roots) == sorted([str(package(v1)), str(package(v2))])  # LIVE held v001


def test_a_stable_write_that_fails_partway_protects_its_package_again(engine, shot, monkeypatch):
    engine.set_setting("publish", "stable_paths", "live")
    v1, v2 = (_publish(engine, shot, f"v00{n}") for n in (1, 2))
    if _stable(engine, v1.parent_id)["elements"]["cache"]["via"] != "hardlink":
        pytest.skip("no hard links here")

    def fails(publish_dir, branch, record, abs_path, publish_name=""):
        # Windows: the staging folder linked the files, then removing it (the write
        # failed) made them writable.
        for path in sorted(engine.publishing.package_dir(record).rglob("*")):
            if path.is_file() and not path.is_symlink():
                unprotect(path)
        raise PermissionError("a file is held open")

    monkeypatch.setattr(sp, "write_stable_folder", fails)
    monkeypatch.setattr(engine.publishing, "_pointed", lambda pointer, publish_id: v1)
    roots = _protected_roots(monkeypatch)
    problems = engine.publishing.refresh_stable_paths(v1.parent_id)  # LIVE held v002
    assert any("LIVE" in problem for problem in problems)
    assert str(engine.publishing.package_dir(v1)) in roots
    assert writable_files(engine.publishing.package_dir(v1)) == []


@pytest.mark.parametrize("path", ["unwanted", "pointing_at_nothing"])
def test_a_removal_that_fails_partway_protects_the_package_again(engine, shot, monkeypatch, path):
    engine.set_setting("publish", "stable_paths", "live_promoted")
    v1 = _publish(engine, shot, "v001")
    engine.promote_publish_version(v1.id)
    if _stable(engine, v1.parent_id, "promoted")["elements"]["cache"]["via"] != "hardlink":
        pytest.skip("no hard links here")

    def held_open(folder):
        # Windows: the first link is made writable (and with it the package's file),
        # then a file held open (a Maya reference) stops the removal.
        first = next(
            p for p in sorted(folder.rglob("*")) if p.is_file() and p.name != "stable.json"
        )
        unprotect(first)
        raise PermissionError(f"{first} is held open")

    monkeypatch.setattr(sp, "remove_tree", held_open)
    if path == "unwanted":
        engine.set_setting("publish", "stable_paths", "live")
    else:
        monkeypatch.setattr(engine.publishing, "_pointed", lambda pointer, publish_id: None)
    problems = engine.publishing.refresh_stable_paths(v1.parent_id)
    assert any("PROMOTED" in problem for problem in problems)
    assert writable_files(engine.publishing.package_dir(v1)) == []


def _old_link_tree_layout(source):
    """What the rglob walk this replaced put in a rebuilt bundle folder."""
    layout = {}
    for child in sorted(source.rglob("*")):
        rel = child.relative_to(source).as_posix()
        if child.is_dir():
            layout[rel] = "dir"
        elif child.is_file():
            layout[rel] = child.read_bytes()
    return layout


def _layout(target):
    return {
        child.relative_to(target).as_posix(): "dir" if child.is_dir() else child.read_bytes()
        for child in target.rglob("*")
    }


def test_a_bundle_is_rebuilt_as_the_rglob_walk_did_one_link_per_file(tmp_path, monkeypatch):
    source = tmp_path / "bundle"
    (source / "a" / "b").mkdir(parents=True)
    (source / "a" / "b" / "deep.txt").write_bytes(b"deep")
    (source / "a-c").write_bytes(b"dash")
    (source / ".hidden").write_bytes(b"dot")
    (source / "empty").mkdir()
    try:
        os.symlink(source / "a-c", source / "file_link")
        os.symlink(source / "missing", source / "broken_link")
        os.symlink(source / "a", source / "folder_link", target_is_directory=True)
    except (OSError, NotImplementedError):
        pass
    if hasattr(os, "mkfifo"):
        os.mkfifo(source / "pipe")
    expected = _old_link_tree_layout(source)
    assert sp._link_tree(source, tmp_path / "out") == "hardlink"
    assert _layout(tmp_path / "out") == expected
    assert os.path.samefile(source / "a" / "b" / "deep.txt", tmp_path / "out/a/b/deep.txt")

    frames = tmp_path / "frames"
    frames.mkdir()
    for frame in range(50):
        (frames / f"f.{frame:04d}.exr").write_bytes(b"x")
    stat = mock.patch("os.stat", wraps=os.stat)
    lstat = mock.patch("os.lstat", wraps=os.lstat)
    mkdir = mock.patch("pathlib.Path.mkdir", autospec=True, side_effect=Path.mkdir)
    with stat as stat, lstat as lstat, mkdir as mkdir:
        assert sp._link_tree(frames, tmp_path / "frames_out") == "hardlink"
    assert mkdir.call_count == 1  # the folder itself, not once per file
    assert stat.call_count + lstat.call_count < 10
    assert len(list((tmp_path / "frames_out").iterdir())) == 50


def test_deleting_a_version_moves_its_stable_folders_off_it(engine, shot):
    engine.set_setting("publish", "stable_paths", "live_promoted")
    v1, v2 = (_publish(engine, shot, f"v00{n}") for n in (1, 2))
    folder = engine.publishing.stable_dir(v1.parent_id)
    engine.promote_publish_version(v2.id)
    engine.delete_version(v2.id)
    # As resolve: live drops to the newest one left, nothing promoted is served.
    assert _stable(engine, v1.parent_id)["number"] == 1
    assert (folder / "LIVE" / "hero.abc").read_text() == "alembic v001"
    assert not (folder / "PROMOTED").exists()
    # The pointers were left alone: a restore brings both back.
    engine.restore_version(v2.id)
    assert _stable(engine, v1.parent_id)["number"] == 2
    assert _stable(engine, v1.parent_id, "promoted")["number"] == 2


def test_a_deleted_versions_package_is_protected_again(engine, shot, monkeypatch):
    engine.set_setting("publish", "stable_paths", "live")
    v1, v2 = (_publish(engine, shot, f"v00{n}") for n in (1, 2))
    if _stable(engine, v1.parent_id)["elements"]["cache"]["via"] != "hardlink":
        pytest.skip("no hard links here")
    real = sp.remove_tree

    def as_windows(folder):
        for path in sorted(folder.rglob("*")):
            if path.is_file() and not path.is_symlink():
                unprotect(path)
        real(folder)

    monkeypatch.setattr(sp, "remove_tree", as_windows)
    engine.delete_version(v2.id)  # LIVE held v002 and drops to v001
    assert _stable(engine, v1.parent_id)["number"] == 1
    assert writable_files(engine.publishing.package_dir(v2)) == []


def test_tm4_names_keep_the_paths_tm4_scenes_reference(tmp_path):
    files = {"v003/hero_v003.usd": b"#usda 1.0", "v003/hero_v003.abc": b"alembic"}
    for rel, data in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(data)
    elements = [{"role": "usd", "path": "v003/hero_v003.usd"}]
    elements.append({"role": "alembic", "path": "v003/hero_v003.abc"})
    record = Record.new("publish_version", None, "arda", {"number": 3, "elements": elements})
    # TM4's own LIVE folder (no stable.json): replaced, under the same names.
    (tmp_path / "LIVE").mkdir()
    (tmp_path / "LIVE" / "USD_hero.usda").write_text("old")
    info = sp.write_stable_folder(
        tmp_path, "live", record, lambda p: tmp_path / p, "hero", tm4_names=True
    )
    assert info["elements"]["usd"]["path"] == "USD_hero.usda"
    assert info["elements"]["alembic"]["path"] == "ALEMBIC_hero.abc"
    stub = (tmp_path / "LIVE" / "USD_hero.usda").read_text()
    assert "subLayers = [@../v003/hero_v003.usd@]" in stub
    assert (tmp_path / "LIVE" / "ALEMBIC_hero.abc").read_bytes() == b"alembic"


def test_a_publish_imported_from_tm4_keeps_tm4_names(engine, shot, monkeypatch):
    engine.set_setting("publish", "stable_paths", "live")
    v1 = _publish(engine, shot, "v001")
    folder = engine.publishing.stable_dir(v1.parent_id)
    assert (folder / "LIVE" / "hero.usd").is_file()  # a TM5 publish: TM5's names
    real_get = engine.publishing.ctx.get

    def get(record_id, kind=None):
        record = real_get(record_id, kind)
        if record.kind == "publish":  # as the TM4 importer writes it
            record = dataclasses.replace(record, meta={"tm4": {"id": 7}})
        return record

    monkeypatch.setattr(engine.publishing.ctx, "get", get)
    _publish(engine, shot, "v002")
    name = shot["work"].body["name"]
    assert {p.name for p in (folder / "LIVE").iterdir()} == {
        f"CACHE_{name}.abc",
        "stable.json",
        f"USD_{name}.usda",
    }
