from __future__ import annotations

import shutil
import subprocess

import pytest

from tik_manager5 import media

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def test_find_ffmpeg_prefers_the_setting_then_the_environment(tmp_path, monkeypatch):
    configured = tmp_path / "tools" / ("ffmpeg.exe" if media.sys.platform == "win32" else "ffmpeg")
    configured.parent.mkdir()
    configured.write_text("")
    env = tmp_path / "env_ffmpeg"
    env.write_text("")
    monkeypatch.setenv("TIK_FFMPEG", str(env))
    assert media.find_ffmpeg(str(configured)) == str(configured)
    assert media.find_ffmpeg(str(configured.parent)) == str(configured)  # a folder works
    assert media.find_ffmpeg(str(tmp_path / "missing")) == str(env)
    monkeypatch.delenv("TIK_FFMPEG")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert media.find_ffmpeg() is None


def test_without_ffmpeg_the_conversion_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "find_ffmpeg", lambda configured=None: None)
    with pytest.raises(media.MediaError, match="ffmpeg was not found"):
        media.sequence_to_mp4({"pattern": "a.####.jpg", "first": 1}, tmp_path, tmp_path / "a.mp4")


@needs_ffmpeg
def test_a_sequence_becomes_an_mp4(tmp_path):
    frames = tmp_path / "frames"
    frames.mkdir()
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
            "-i", "testsrc=size=321x181:rate=24", "-frames:v", "5",
            "-start_number", "1001", str(frames / "cam.%04d.png"),
        ],
        check=True,
    )  # fmt: skip
    out = media.sequence_to_mp4(
        {"pattern": "cam.####.png", "first": 1001, "padding": 4},
        frames,
        tmp_path / "review" / "cam.mp4",
        fps=25,
        crf=30,
    )
    assert out.is_file() and out.stat().st_size > 0  # odd size padded, so H.264 took it
    assert out.read_bytes()[4:8] == b"ftyp"


@needs_ffmpeg
def test_a_failed_conversion_leaves_no_file(tmp_path):
    (tmp_path / "cam.1001.jpg").write_bytes(b"not an image")
    (tmp_path / "cam.1002.jpg").write_bytes(b"not an image")
    with pytest.raises(media.MediaError, match="cam.####.jpg"):
        media.sequence_to_mp4(
            {"pattern": "cam.####.jpg", "first": 1001}, tmp_path, tmp_path / "x.mp4"
        )
    assert not (tmp_path / "x.mp4").exists()
