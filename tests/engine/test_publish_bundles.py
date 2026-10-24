"""A folder element is a bundle: hashed as a whole, recorded with its pieces (TM5-113)."""

from __future__ import annotations

import os
from unittest import mock

import pytest

from tik_manager5.engine import publishing
from tik_manager5.engine.errors import PublishError
from tik_manager5.engine.protect import unprotect
from tik_manager5.engine.publishing import hash_file, inputs_from_paths
from tik_manager5.plugins import ExtractedElement
from tik_manager5.workflows.runs import hash_path

from .conftest import FakeSceneHandler


@pytest.fixture
def ticket(engine, shot):
    work_version = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    return engine.prepare_publish(work_version.id)


def _playblast(ticket):
    folder = ticket.directory / "main_preview"
    folder.mkdir()
    for camera in ("persp", "shotCam"):
        for frame in (1001, 1002):
            (folder / f"{camera}.{frame}.jpg").write_bytes(f"{camera}{frame}".encode())
    pieces = {
        "persp": {"path": "persp.1001-1002#.jpg", "extension": ".jpg", "sequential": True},
        "shotCam": {"path": "shotCam.1001-1002#.jpg", "extension": ".jpg", "sequential": True},
    }
    return folder, pieces


def test_a_folder_element_is_a_bundle_with_pieces(engine, ticket):
    folder, pieces = _playblast(ticket)
    (ticket.directory / "scene.ma").write_text("maya")
    pv = engine.commit_publish(
        ticket,
        [
            ("source", ticket.directory / "scene.ma"),
            ExtractedElement("preview", folder, {"bundled": True, "bundle_info": pieces}),
        ],
        "source",
    )
    preview = pv.body["elements"][1]
    assert preview["bundled"] is True
    # Each sequential piece also carries the frame sequence found on disk (TM5-166).
    assert {
        k: {f: v for f, v in p.items() if f not in ("sequence", "files", "size", "sha256")}
        for k, p in preview["pieces"].items()
    } == pieces
    assert all(p["sequence"]["count"] >= 2 for p in preview["pieces"].values())
    assert preview["path"] == ticket.rel_dir + "/main_preview"
    assert (preview["sha256"], preview["size"]) == hash_path(folder) == hash_file(folder)
    assert engine.verify_publish_version(pv.id) == []
    # One image of the sequence belongs to the bundle's publish version.
    image = folder / "shotCam.1002.jpg"
    assert inputs_from_paths(engine.ctx, [str(image)]) == [pv.id]

    unprotect(image)  # published files are read-only (TM5-125): a forced change
    image.write_bytes(b"changed")
    # The manifest's hash tree names the file that changed (TM5-167).
    assert engine.verify_publish_version(pv.id) == [
        f"preview: {preview['path']} does not match its hash",
        "preview: shotCam.1002.jpg does not match its hash",
    ]


def test_a_piece_may_not_leave_its_folder(engine, ticket):
    folder, _pieces = _playblast(ticket)
    bad = {"x": {"path": "../../elsewhere.jpg"}}
    with pytest.raises(PublishError, match="inside its folder"):
        element = ExtractedElement("preview", folder, {"pieces": bad})
        engine.commit_publish(ticket, [element], "preview")


def test_an_empty_folder_is_refused(engine, ticket):
    (ticket.directory / "empty").mkdir()
    with pytest.raises(PublishError, match="is empty"):
        engine.commit_publish(ticket, [("preview", ticket.directory / "empty")], "preview")


def test_verify_reads_a_folder_once(engine, ticket, monkeypatch):
    folder, pieces = _playblast(ticket)
    pv = engine.commit_publish(
        ticket,
        [ExtractedElement("preview", folder, {"bundled": True, "bundle_info": pieces})],
        "preview",
    )
    walked = []
    real = publishing.hash_tree

    def counted(path):
        walked.append(path)
        return real(path)

    monkeypatch.setattr(publishing, "hash_tree", counted)
    assert engine.verify_publish_version(pv.id) == []
    assert len(walked) == 1  # not again to compare, nor to name the files
    image = folder / "persp.1001.jpg"
    unprotect(image)
    image.write_bytes(b"changed")
    walked.clear()
    assert engine.verify_publish_version(pv.id) == [
        f"preview: {pv.body['elements'][0]['path']} does not match its hash",
        "preview: persp.1001.jpg does not match its hash",
    ]
    assert len(walked) == 1


def _messy_tree(root):
    (root / "a" / "b").mkdir(parents=True)
    (root / "a" / "b" / "deep.txt").write_bytes(b"deep")
    (root / "a-c").write_bytes(b"dash")  # sorts before "a/b" as a string, after as a path
    (root / ".hidden").write_bytes(b"dot")
    (root / "empty").mkdir()
    if hasattr(os, "symlink"):
        try:
            os.symlink(root / "a-c", root / "file_link")
            os.symlink(root / "missing", root / "broken_link")
            os.symlink(root / "a", root / "folder_link", target_is_directory=True)
        except OSError:
            pass
    return root


def test_hash_tree_matches_the_rglob_walk_without_a_stat_per_file(tmp_path):
    root = _messy_tree(tmp_path / "bundle")
    expected = {}
    for child in sorted(p for p in root.rglob("*") if p.is_file()):
        expected[child.relative_to(root).as_posix()] = list(hash_file(child))
    sha, size, files = publishing.hash_tree(root)
    assert list(files.items()) == list(expected.items())  # same order too
    assert sha == publishing._tree_digest(expected) and (sha, size) == hash_file(root)
    assert publishing.hash_tree(tmp_path / "missing") == (publishing._tree_digest({}), 0, {})

    frames = tmp_path / "frames"
    frames.mkdir()
    for frame in range(50):
        (frames / f"f.{frame:04d}.jpg").write_bytes(b"x")
    with mock.patch("os.stat", wraps=os.stat) as stat:
        publishing.hash_tree(frames)
    assert stat.call_count < 10
