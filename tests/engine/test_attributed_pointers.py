"""Attributed promote and set live, rebuilt pointers and read-only packages (TM5-125)."""

from __future__ import annotations

import stat
import sys

import pytest

from tik_manager5.engine.protect import protect_tree, remove_tree, unprotect, writable_files
from tik_manager5.engine.publishing import MANIFEST_NAME, live_pointer, promoted_pointer
from tik_manager5.engine.roles import PRESETS, lowest_role_with

from .conftest import ADAM, FakeSceneHandler


def _extract(files):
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
def versions(engine, shot):
    wv = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    return [
        engine.publish(wv.id, _extract({"m": ("a.abc", str(n).encode())}), "m") for n in range(1, 4)
    ]


def test_promote_and_set_live_write_who_and_why_first(engine, make_engine, versions):
    p1, p2, _p3 = versions
    publish = p1.parent_id
    engine.promote_publish_version(p2.id, reason="client approved")
    promoted = engine.index.current(publish, "promoted")
    assert promoted.created_by == "arda" and promoted.host
    assert promoted.body["value"]["publish_version_id"] == p2.id
    assert promoted.body["value"]["reason"] == "client approved"
    assert promoted.body["value"]["latest_number"] == 3

    other = make_engine(ADAM)
    other.set_live_publish_version(p1.id, reason="v3 has a bad cache")
    engine.index.refresh()
    live_set = engine.index.current(publish, "live_set")
    assert live_set.created_by == ADAM.id and live_set.body["value"]["number"] == 1
    # Promoting what is already promoted writes nothing.
    count = len(engine.index.annotations(publish, "promoted"))
    engine.promote_publish_version(p2.id)
    assert len(engine.index.annotations(publish, "promoted")) == count
    # Only the publishing module writes them.
    with pytest.raises(ValueError, match="own commands"):
        engine.annotate(publish, "promoted", {"publish_version_id": p1.id})


def test_lost_pointers_are_rebuilt_from_annotations(engine, versions):
    p1, p2, p3 = versions
    publish = p1.parent_id
    engine.promote_publish_version(p2.id)
    engine.set_live_publish_version(p1.id)
    assert engine.publishing.expected_pointers(publish) == {"live": p1.id, "promoted": p2.id}
    # A sync folder loses both pointers.
    engine.store.backend.pointers.clear()
    assert engine.resolve(publish, via="promoted") is None
    moved = engine.repair_pointers()
    assert len(moved) == 2
    assert engine.store.read_pointer(promoted_pointer(publish)).value == p2.id
    assert engine.store.read_pointer(live_pointer(publish)).value == p1.id
    assert engine.repair_pointers() == []
    # A publish after the set live moves live on, and so does the rebuilt pointer.
    wv = engine.get(p3.body["work_version_id"])
    p4 = engine.publish(wv.id, _extract({"m": ("a.abc", b"4")}), "m")
    engine.store.backend.pointers.pop(live_pointer(publish))
    engine.repair_pointers()
    assert engine.store.read_pointer(live_pointer(publish)).value == p4.id


@pytest.mark.parametrize("move", ["set_live_publish_version", "promote_publish_version"])
def test_the_floor_covers_versions_other_machines_published(engine, make_engine, shot, move):
    wv = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    p1, _p2 = (engine.publish(wv.id, _extract({"m": ("a.abc", b"%d" % n)}), "m") for n in (1, 2))
    publish = p1.parent_id
    other = make_engine(ADAM)
    other.refresh()
    engine.publish(wv.id, _extract({"m": ("a.abc", b"3")}), "m")  # other has not seen v3
    getattr(other, move)(p1.id)
    field = "live_set" if move == "set_live_publish_version" else "promoted"
    assert other.index.current(publish, field).body["value"]["latest_number"] == 3
    if field == "live_set":
        assert other.publishing.expected_pointers(publish)["live"] == p1.id
        assert other.publishing.repair_pointers(publish, dry_run=True) == []


def test_promote_needs_supervisor_not_lead(engine, make_engine, versions):
    assert lowest_role_with("promote", PRESETS).name == "supervisor"
    assert "promote" not in PRESETS["lead"].capabilities
    assert {"promote"} <= PRESETS["supervisor"].capabilities - PRESETS["lead"].capabilities


def test_published_files_are_read_only(engine, versions, tmp_path):
    package = engine.publishing.package_dir(versions[0])
    files = [package / "a.abc", package / MANIFEST_NAME]
    for path in files:
        assert not path.stat().st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)
    assert writable_files(package) == []
    # Unprotect gives back only the owner's write bit, never 0o777. Windows has one
    # read-only attribute for everyone, so there a writable file always reads 0o666.
    unprotect(files[0])
    mode = stat.S_IMODE(files[0].stat().st_mode)
    if sys.platform == "win32":
        assert mode & stat.S_IWUSR
    else:
        assert mode & 0o777 == mode & 0o755
    assert writable_files(package) == [files[0]]
    assert protect_tree(package) == [] and writable_files(package) == []


def test_write_protect_off_and_remove_tree(engine, shot, tmp_path):
    engine.set_setting("publish", "write_protect", False)
    wv = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    pv = engine.publish(wv.id, _extract({"m": ("a.abc", b"1")}), "m")
    package = engine.publishing.package_dir(pv)
    assert writable_files(package)
    folder = tmp_path / "protected"
    (folder / "sub").mkdir(parents=True)
    (folder / "sub" / "x.exr").write_bytes(b"x")
    protect_tree(folder)
    remove_tree(folder)
    assert not folder.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX write bits and symlinks")
def test_protect_tree_walks_nested_files_in_order_and_skips_symlinks(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_bytes(b"k")
    package = tmp_path / "package"
    for name in ("b/z.exr", "a/deep/y.exr", "x.abc", ".hidden"):
        (package / name).parent.mkdir(parents=True, exist_ok=True)
        (package / name).write_bytes(b"1")
    (package / "link.txt").symlink_to(outside / "keep.txt")
    (package / "linked_dir").symlink_to(outside, target_is_directory=True)
    expected = [package / n for n in (".hidden", "a/deep/y.exr", "b/z.exr", "x.abc")]
    assert writable_files(package) == expected  # sorted, symlinks left out
    assert protect_tree(package) == [] and writable_files(package) == []
    assert (outside / "keep.txt").stat().st_mode & stat.S_IWUSR  # never followed
    assert writable_files(package / "x.abc") == []  # a file root
    unprotect(package / "x.abc")
    assert writable_files(package / "x.abc") == [package / "x.abc"]
    assert writable_files(package / "link.txt") == [] and writable_files(tmp_path / "no") == []
