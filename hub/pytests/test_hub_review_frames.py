"""The per-machine cache of a reviewed movie's frames (TM5-200)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tik_manager5 import media
from tik_manager5_hub import review_frames
from tik_manager5_hub.review_frames import WINDOW, FrameStore, default_root

MB = 1024**2


class Pulls(list):
    movie_end = 1_000_000


@pytest.fixture
def pulls(monkeypatch):
    """``(start, count)`` of each pull, with ``extract_frames`` faked for a movie that
    ends at ``movie_end``."""
    calls = Pulls()

    def extract(movie, folder, start, count, **_options):
        calls.append((start, count))
        Path(folder).mkdir(parents=True, exist_ok=True)
        paths = [
            Path(folder) / f"{n:06d}.jpg" for n in range(start, min(start + count, calls.movie_end))
        ]
        for path in paths:
            path.write_bytes(b"jpg")
        return [str(p) for p in paths]

    monkeypatch.setattr(media, "extract_frames", extract)
    return calls


@pytest.fixture
def movie(tmp_path):
    path = tmp_path / "shot.mp4"
    path.write_bytes(b"mp4")
    return str(path)


def _numbers(paths):
    return [int(p.stem) for p in paths]


def test_store_reports_unavailable_without_ffmpeg(tmp_path, movie, monkeypatch):
    monkeypatch.setattr(media, "find_ffmpeg", lambda configured=None: None)
    store = FrameStore(movie, "abc", 10, root=tmp_path / "review_frames")
    assert store.available() is False
    with pytest.raises(media.MediaError, match="ffmpeg was not found"):
        store.ensure(0)


def test_missing_media_is_reported_not_raised(tmp_path, movie, monkeypatch):
    monkeypatch.setattr(media, "find_ffmpeg", lambda configured=None: "ffmpeg")
    root = tmp_path / "review_frames"
    assert FrameStore(movie, "abc", 10, root=root).available() is True
    gone = FrameStore(str(tmp_path / "gone.mp4"), "abc", 10, root=root)
    assert gone.available() is False
    assert gone.path(3) is None


def test_store_ensure_fills_a_window_and_reuses_it(tmp_path, movie, pulls):
    store = FrameStore(movie, "abc", 1000, root=tmp_path / "review_frames")
    assert store.path(100) is None
    first, last = 100 - WINDOW // 4, 100 + 3 * WINDOW // 4
    assert _numbers(store.ensure(100)) == list(range(first, last))
    assert pulls == [(first, WINDOW)]
    assert store.path(100) == tmp_path / "review_frames" / "abc" / "000100.jpg"
    store.ensure(100)
    assert len(pulls) == 1  # all cached
    store.ensure(110)
    assert pulls[1:] == [(last, 10)]  # only what is missing


def test_store_pulls_each_missing_stretch_once(tmp_path, movie, pulls):
    store = FrameStore(movie, "abc", 20, root=tmp_path / "review_frames")
    assert _numbers(store.ensure(2)) == list(range(20))  # clamped to the movie
    for n in (4, 5, 12):
        store.path(n).unlink()
    store.ensure(19)
    assert pulls == [(0, 20), (12, 1)]
    store.ensure(0)
    assert pulls[2:] == [(4, 2)]


def test_store_learns_the_real_end_of_a_movie_shorter_than_recorded(tmp_path, movie, pulls):
    pulls.movie_end = 72
    store = FrameStore(movie, "abc", 96, root=tmp_path / "review_frames")
    assert store.known_end is None
    assert _numbers(store.ensure(40)) == list(range(28, 72))
    assert pulls == [(28, WINDOW)]
    assert store.known_end == 72
    for index in (40, 71, 90):  # nothing is asked for beyond the end again
        assert _numbers(store.ensure(index)) == list(range(index - 12, 72))
    assert len(pulls) == 1


def test_store_starting_past_the_real_end_finds_it_stepping_back(tmp_path, movie, pulls):
    pulls.movie_end = 72
    store = FrameStore(movie, "abc", 96, root=tmp_path / "review_frames")
    assert store.ensure(95) == []
    assert store.known_end == 83  # no frame from here on is all this pull says
    assert _numbers(store.ensure(82)) == [70, 71]
    assert store.known_end == 72


def test_store_stops_at_a_short_pull(tmp_path, movie, pulls):
    store = FrameStore(movie, "abc", 48, root=tmp_path / "review_frames")
    store.ensure(12)
    for n in (*range(10, 20), *range(30, 48)):
        store.path(n).unlink()
    pulls.clear()
    pulls.movie_end = 10
    store.ensure(12)
    assert pulls == [(10, 10)]  # the second stretch is past the end


def test_ensure_raises_what_ffmpeg_says(tmp_path, movie, monkeypatch):
    def fail(*_args, **_options):
        raise media.MediaError("ffmpeg could not read shot.mp4")

    monkeypatch.setattr(media, "extract_frames", fail)
    with pytest.raises(media.MediaError, match="shot.mp4"):
        FrameStore(movie, "abc", 20, root=tmp_path / "review_frames").ensure(0)


@pytest.mark.parametrize("sha256", ["", "..", "a/b"])
def test_a_movie_folder_is_always_inside_the_root(tmp_path, movie, sha256):
    with pytest.raises(ValueError, match="sha256"):
        FrameStore(movie, sha256, 20, root=tmp_path / "review_frames")


def _movie_folder(root, name, age):
    """A cached movie of 1 MB last used ``age`` seconds after a fixed moment."""
    folder = root / name
    folder.mkdir(parents=True)
    picture = folder / "000000.jpg"
    picture.write_bytes(bytes(MB))
    for path in (picture, folder):
        os.utime(path, (1_700_000_000 + age, 1_700_000_000 + age))
    return folder


def test_frame_cache_stays_under_cap(tmp_path):
    root = tmp_path / "review_frames"
    for age, name in enumerate(("second", "first", "third")):
        _movie_folder(root, name, age)
    # Stepping through a movie counts as using it, though nothing is pulled.
    assert FrameStore("gone.mp4", "second", 1, root=root).path(0)
    assert FrameStore.trim(root, cap=2 * MB) == MB
    assert sorted(p.name for p in root.iterdir()) == ["second", "third"]
    assert FrameStore.trim(root, cap=2 * MB) == 0


def test_trim_touches_only_the_frame_cache(tmp_path):
    other = _movie_folder(tmp_path / "pictures", "mine", 0)
    assert FrameStore.trim(other.parent, cap=0) == 0
    assert (other / "000000.jpg").exists()
    root = tmp_path / "review_frames"
    assert FrameStore.trim(root, cap=0) == 0  # nothing cached yet
    _movie_folder(root, "abc", 0)
    (root / "stray.txt").write_text("kept")
    if sys.platform != "win32":
        (root / "link").symlink_to(other, target_is_directory=True)
    assert FrameStore.trim(root, cap=0) == MB
    assert not (root / "abc").exists()
    assert (root / "stray.txt").exists() and (other / "000000.jpg").exists()


def test_the_default_root_is_in_the_machine_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("TIK_CACHE_DIR", str(tmp_path / "cache"))
    assert default_root() == tmp_path / "cache" / "review_frames"
    assert FrameStore("a.mp4", "abc", 1).folder == default_root() / "abc"


def test_the_module_needs_no_qt():
    code = "import sys, tik_manager5_hub.review_frames; print('PySide6' in sys.modules)"
    paths = [str(Path(m.__file__).parents[1]) for m in (review_frames, media)]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(paths)}
    done = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True
    )
    assert done.stdout.strip() == "False"
