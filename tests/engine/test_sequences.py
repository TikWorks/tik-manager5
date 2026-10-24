"""Frame sequences found in folder elements at publish time (TM5-166)."""

from __future__ import annotations

from tik_manager5.engine.sequences import (
    MAX_MISSING,
    Sequence,
    describe_folder,
    find_sequences,
    frame_ranges,
    split_frame,
)

from .conftest import FakeSceneHandler


def test_split_frame():
    assert split_frame("beauty.1001.exr") == ("beauty.", "1001", ".exr")
    assert split_frame("plate_0101.dpx") == ("plate_", "0101", ".dpx")
    assert split_frame("shot.-005.exr") == ("shot.", "-005", ".exr")
    assert split_frame("hero.abc") is None
    assert split_frame("v001notes.txt") is None


def test_find_sequences_groups_by_pattern_and_padding():
    names = [f"beauty.{f:04d}.exr" for f in (1001, 1002, 1003, 1005)]
    names += ["diffuse.1001.exr", "diffuse.1002.exr", "notes.txt", "alone.0001.exr"]
    names += ["wide.998.png", "wide.999.png", "wide.1000.png"]
    sequences, rest = find_sequences(names)
    found = {s.pattern: s for s in sequences}
    assert set(found) == {"beauty.####.exr", "diffuse.####.exr", "wide.###.png"}
    beauty = found["beauty.####.exr"].to_dict("passes")
    assert beauty["pattern"] == "passes/beauty.####.exr"
    assert beauty["first_file"] == "passes/beauty.1001.exr"
    assert (beauty["first"], beauty["last"], beauty["count"]) == (1001, 1005, 4)
    assert beauty["missing"] == [[1004, 1004]] and beauty["missing_count"] == 1
    assert found["wide.###.png"].frames == [998, 999, 1000]
    assert rest == ["alone.0001.exr", "notes.txt"]


def test_describe_folder(tmp_path):
    one = tmp_path / "plate"
    one.mkdir()
    for frame in range(1, 4):
        (one / f"plate.{frame:04d}.exr").write_text("x")
    assert describe_folder(one, {"colorspace": "ACEScg"}) == {
        "sequence": {
            "pattern": "plate.####.exr",
            "first_file": "plate.0001.exr",
            "first": 1,
            "last": 3,
            "padding": 4,
            "count": 3,
            "missing": [],
            "missing_count": 0,
            "colorspace": "ACEScg",
        }
    }
    (one / "readme.txt").write_text("x")
    assert [s["pattern"] for s in describe_folder(one)["sequences"]] == ["plate.####.exr"]
    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / "a.txt").write_text("x")
    assert describe_folder(empty) == {}


def test_a_published_folder_records_its_sequences(engine, shot):
    from tik_manager5.plugins import ExtractedElement

    wv = engine.new_work_version(shot["work"].id, FakeSceneHandler())

    def extract(directory):
        plate = directory / "plate"
        plate.mkdir()
        for frame in (1001, 1002, 1004):
            (plate / f"plate.{frame}.exr").write_text("x")
        board = directory / "board"
        board.mkdir()
        for camera in ("persp", "shotCam"):
            for frame in (1, 2):
                (board / f"{camera}.{frame:04d}.jpg").write_text("x")
        pieces = {
            "persp": {"path": "persp.####.jpg", "sequential": True},
            "shotCam": {"path": "shotCam.####.jpg", "sequential": True},
        }
        return [
            ExtractedElement("render", plate, {"colorspace": "ACEScg"}),
            ExtractedElement("preview", board, {"pieces": pieces}),
        ]

    pv = engine.publish(wv.id, extract, "render")
    render, preview = pv.body["elements"]
    assert render["colorspace"] == "ACEScg"
    assert render["sequence"]["missing"] == [[1003, 1003]]
    assert render["sequence"]["colorspace"] == "ACEScg"
    assert preview["pieces"]["shotCam"]["sequence"]["pattern"] == "shotCam.####.jpg"
    assert preview["pieces"]["persp"]["sequence"]["count"] == 2
    assert len(preview["sequences"]) == 2
    assert engine.verify_publish_version(pv.id) == []


def test_far_apart_frames_never_walk_the_span():
    (sequence,), _ = find_sequences(["cache_1.json", "cache_1729700000.json"])
    data = sequence.to_dict()
    assert data["missing_count"] == 1729699998
    assert data["missing"] == [[2, 1 + MAX_MISSING]]


def test_missing_frames_are_the_first_ones_absent():
    frames = [1, 2, 5, 9, 10, 400]
    data = Sequence("a.", ".exr", 4, frames).to_dict()
    absent = [f for f in range(1, 401) if f not in frames]
    assert data["missing_count"] == len(absent)
    assert data["missing"] == frame_ranges(absent[:MAX_MISSING])  # cut inside a gap
