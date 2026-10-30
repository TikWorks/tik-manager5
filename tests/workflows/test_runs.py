"""Hashing a bundle folder: same files and digest as ``rglob``, without a stat per file."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from unittest import mock

import pytest

from tik_manager5.core.files import bundle_files
from tik_manager5.workflows.runs import hash_path


def _reference(folder: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    for child in sorted(p for p in folder.rglob("*") if p.is_file()):
        data = child.read_bytes()
        digest.update(child.relative_to(folder).as_posix().encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(data).hexdigest().encode("ascii") + b"\n")
        size += len(data)
    return digest.hexdigest(), size


@pytest.fixture
def bundle(tmp_path):
    folder = tmp_path / "main_preview"
    for name in ("a/b/deep.1001.exr", "a/b/deep.1002.exr", ".hidden/x", "z.txt", "A.txt"):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(name.encode())
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "never.txt").write_text("not in the bundle")
    try:
        os.symlink(outside, folder / "linked_dir", target_is_directory=True)
        os.symlink(folder / "z.txt", folder / "linked_file.txt")
        os.symlink(tmp_path / "missing", folder / "broken")
    except (OSError, NotImplementedError):
        pass
    return folder


def test_bundle_files_lists_what_rglob_lists(bundle):
    assert bundle_files(bundle) == sorted(p for p in bundle.rglob("*") if p.is_file())


def test_hash_path_digest_is_unchanged(bundle):
    assert hash_path(bundle) == _reference(bundle)
    single = bundle / "z.txt"
    assert hash_path(single) == (hashlib.sha256(b"z.txt").hexdigest(), 5)


def test_hash_path_does_not_stat_each_file(tmp_path):
    folder = tmp_path / "frames"
    folder.mkdir()
    for frame in range(50):
        (folder / f"f.{frame:04d}.jpg").write_bytes(b"x")
    with mock.patch("os.stat", wraps=os.stat) as stat:
        hash_path(folder)
    assert stat.call_count < 10
