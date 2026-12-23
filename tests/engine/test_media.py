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


def test_find_ffmpeg_takes_a_quoted_path_and_a_download_folder(tmp_path, monkeypatch):
    name = "ffmpeg.exe" if media.sys.platform == "win32" else "ffmpeg"
    download = tmp_path / "ffmpeg-7.1-full_build"
    (download / "bin").mkdir(parents=True)
    (download / "bin" / name).write_text("")
    monkeypatch.delenv("TIK_FFMPEG", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    found = str(download / "bin" / name)
    assert media.find_ffmpeg(str(download)) == found  # the folder ffmpeg unzips to
    assert media.find_ffmpeg(f'"{found}"') == found  # Windows' Copy as path
    assert media.find_ffmpeg(f'  "{download}"  ') == found


def test_without_ffmpeg_the_conversion_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "find_ffmpeg", lambda configured=None: None)
    with pytest.raises(media.MediaError, match="ffmpeg was not found"):
        media.sequence_to_video({"pattern": "a.####.jpg", "first": 1}, tmp_path, tmp_path / "a.mp4")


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
    out = media.sequence_to_video(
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
        media.sequence_to_video(
            {"pattern": "cam.####.jpg", "first": 1001}, tmp_path, tmp_path / "x.mp4"
        )
    assert not (tmp_path / "x.mp4").exists()


@pytest.mark.skipif(media.sys.platform == "win32", reason="the fake ffmpeg is a script")
def test_a_failure_with_non_ascii_output_is_a_media_error(tmp_path):
    # ffmpeg reports the input path as UTF-8 bytes; neither those nor a stray byte the
    # locale cannot decode may escape as a UnicodeDecodeError past MediaError.
    fake = tmp_path / "ffmpeg"
    fake.write_text(
        f"#!{media.sys.executable}\n"
        "import pathlib, sys\n"
        "pathlib.Path(sys.argv[-1]).write_bytes(b'partial')\n"
        "line = '\u30ad\u30e3\u30e9/a.%04d.jpg: missing'.encode()\n"
        "sys.stderr.buffer.write(line + b' \\xff\\x81\\n')\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    with pytest.raises(media.MediaError, match="\u30ad\u30e3\u30e9/a.%04d.jpg: missing"):
        media.sequence_to_video(
            {"pattern": "a.####.jpg", "first": 1}, tmp_path, tmp_path / "x.mp4", ffmpeg=str(fake)
        )
    assert not (tmp_path / "x.mp4").exists()


def test_codecs_from_the_settings():
    assert media.codec_of("png") == "h264"  # TM4's playblast codec name
    assert media.codec_of("H.265") == "h265" and media.codec_of("ProRes") == "prores"
    assert media.video_extension("prores") == ".mov" and media.video_extension("h265") == ".mp4"


def test_a_bundled_ffmpeg_is_found(tmp_path, monkeypatch):
    import sys

    python = tmp_path / "bin" / "python"
    python.parent.mkdir()
    python.write_text("")
    bundled = tmp_path / "ffmpeg" / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")
    bundled.parent.mkdir()
    bundled.write_text("")
    monkeypatch.setattr(sys, "executable", str(python))
    monkeypatch.delenv("TIK_FFMPEG", raising=False)
    assert media.find_ffmpeg() == str(bundled)


def test_probe_returns_none_without_ffmpeg(tmp_path):
    movie = tmp_path / "a.mp4"
    movie.write_bytes(b"mp4")
    assert media.probe(movie, ffmpeg=str(tmp_path / "no_ffmpeg")) == (None, None)


def _movie(folder, frames, fps):
    """``frames`` numbered images made into a movie at ``fps``."""
    images = folder / "images"
    images.mkdir()
    subprocess.run(
        [
            media.find_ffmpeg(None), "-hide_banner", "-loglevel", "error", "-f", "lavfi",
            "-i", "testsrc=size=64x64:rate=24", "-frames:v", str(frames),
            "-start_number", "1001", str(images / "cam.%04d.png"),
        ],
        check=True,
    )  # fmt: skip
    return media.sequence_to_video(
        {"pattern": "cam.####.png", "first": 1001, "padding": 4},
        images,
        folder / "cam.mp4",
        fps=fps,
    )


@pytest.mark.skipif(not media.find_ffmpeg(None), reason="needs ffmpeg")
def test_probe_counts_frames_of_a_made_movie(tmp_path):
    assert media.probe(_movie(tmp_path, 5, 24)) == (5, 24.0)


@pytest.mark.skipif(not media.find_ffmpeg(None), reason="needs ffmpeg")
def test_probe_never_raises_on_what_is_not_a_movie(tmp_path):
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"mp4")
    _movie(tmp_path, 1, 24)
    for path in (broken, tmp_path / "gone.mp4", tmp_path / "images" / "cam.1001.png", "a\0.mp4"):
        assert media.probe(path) == (None, None)
