"""Pre-flight checks (TM5-153): fps, all four frame range values with handles and rolls,
the pinned DCC version as a spec, and the work's last DCC version."""

from __future__ import annotations

import pytest

from tik_manager5.engine.preflight import (
    VersionSpec,
    expected_ranges,
    pinned_version,
    preflight,
    version_numbers,
)

SHOT = {"fps": 25, "start_frame": 1001, "end_frame": 1100}


def _scene(**kw):
    scene = {
        "dcc": "maya",
        "dcc_version": "2025",
        "fps": 25.0,
        "ranges": [1001.0, 1001.0, 1100.0, 1100.0],
        "single_range": False,
    }
    scene.update(kw)
    return scene


def test_version_numbers():
    assert version_numbers("20.5.410") == (20, 5, 410)
    assert version_numbers("Maya 2025") == (2025,)
    assert version_numbers("15.1v2") == (15, 1, 2)
    assert version_numbers(None) == ()


@pytest.mark.parametrize(
    "spec, version, ok",
    [
        ("2025", "2025", True),
        ("2025", "2025.2", True),
        ("2025", "2024", False),
        ("2025.*", "2025.3", True),
        ("2025.2", "2025.1", False),
        (">=20.5,<21", "20.5.410", True),
        (">=20.5,<21", "21.0.1", False),
        (">=20.5,<21", "20.0.600", False),
        ("> 20.9", "20.10", True),
        ("!=2024", "2025", True),
        ("==4.2", "4.2.0", True),
        ("<=4.1", "4.2", False),
        ("2025", "", False),
    ],
)
def test_version_specs(spec, version, ok):
    assert VersionSpec.parse(spec).matches(version) is ok


@pytest.mark.parametrize("bad", ["", " , ", "latest", ">=x"])
def test_unreadable_specs(bad):
    with pytest.raises(ValueError):
        VersionSpec.parse(bad)


def test_pinned_version_reads_the_table_then_tm4_keys():
    assert pinned_version({"dcc_versions": {"maya": "2025"}, "maya_version": "2024"}, "Maya") == (
        "2025"
    )
    assert pinned_version({"maya_version": 2024}, "maya") == "2024"
    assert pinned_version({"dcc_versions": {"max": "2026"}}, "3dsmax") == "2026"
    assert pinned_version({}, "maya") == ""


def test_expected_ranges_with_handles_and_rolls():
    meta = dict(SHOT, pre_handle=8, post_handle=8, pre_roll=10, post_roll=5)
    assert expected_ranges(meta) == (983, 993, 1108, 1113)
    assert expected_ranges(meta, single_range=True) == (993, 993, 1108, 1108)
    assert expected_ranges(SHOT) == (1001, 1001, 1100, 1100)
    assert expected_ranges({"start_frame": 10}) is None
    assert expected_ranges({"start_frame": 10, "end_frame": 5}) is None


def test_a_matching_scene_finds_nothing():
    assert preflight(SHOT, _scene()) == []
    assert preflight(SHOT, _scene(fps=25.0004)) == []  # within the tolerance


def test_fps_and_range_findings_are_fixable_warnings():
    meta = dict(SHOT, pre_handle=8, post_handle=8, pre_roll=10)
    fps, ranges = preflight(meta, _scene(fps=24.0))
    assert fps.key == "fps" and fps.fixable and not fps.blocking
    assert fps.message == "The scene runs at 24 fps; the project says 25 fps."
    assert ranges.key == "frame_range" and ranges.expected == [983, 993, 1108, 1108]
    assert ranges.message == (
        "The scene's frame range is 1001-1100 (animation 1001-1100); "
        "the project says 993-1108 (animation 983-1108)."
    )


def test_a_single_range_dcc_compares_the_range_with_handles():
    meta = dict(SHOT, pre_handle=8, post_handle=8, pre_roll=10)
    scene = _scene(dcc="nuke", single_range=True, ranges=[993, 993, 1108, 1108])
    assert preflight(meta, scene) == []
    (found,) = preflight(meta, _scene(dcc="nuke", single_range=True))
    assert found.message.endswith("the project says 993-1108.")


def test_policies_block_or_switch_a_check_off():
    policies = {"fps": "block", "frame_range": "off"}
    found = preflight(SHOT, _scene(fps=24.0, ranges=[1, 1, 10, 10]), policies=policies)
    assert [(f.key, f.blocking) for f in found] == [("fps", True)]
    found = preflight(SHOT, _scene(fps=24.0), policies={"fps": "nonsense"})
    assert not found[0].blocking  # an unknown policy warns


def test_a_dcc_without_fps_or_ranges_is_not_judged_on_them():
    assert preflight(SHOT, _scene(fps=None, ranges=None)) == []


def test_the_pinned_dcc_version():
    meta = {"dcc_versions": {"maya": ">=2025,<2026"}}
    assert preflight(meta, _scene(dcc_version="2025.3")) == []
    (found,) = preflight(meta, _scene(dcc_version="2024.2"), policies={"dcc_version": "block"})
    assert found.key == "dcc_version" and found.blocking and not found.fixable
    assert found.message == "This is Maya 2024.2; the project pins Maya >=2025,<2026."
    (found,) = preflight({"maya_version": "latest"}, _scene(), policies={"dcc_version": "block"})
    assert "not a readable version" in found.message and not found.blocking
    assert preflight(meta, _scene(dcc_version="2024"), policies={"dcc_version": "off"}) == []


def test_before_open_only_versions_are_checked():
    meta = dict(SHOT, maya_version="2026")
    found = preflight(meta, _scene(fps=24.0), action="open")
    assert [f.key for f in found] == ["dcc_version"]


def test_a_work_saved_in_a_newer_major_version_warns():
    (found,) = preflight({}, _scene(dcc_version="2024.2"), work_dcc_version="2025.1")
    assert found.key == "work_dcc_version" and not found.blocking
    assert preflight({}, _scene(dcc_version="2025.3"), work_dcc_version="2025.1") == []
    assert preflight({}, _scene(dcc_version="2026"), work_dcc_version="2025") == []


def test_the_engine_reads_metadata_settings_and_the_work(engine, shot, handler):
    project = shot["project"]
    engine.set_metadata(project.id, "fps", 25)
    engine.set_metadata(project.id, "dcc_versions", {"maya": "2026"})
    engine.set_setting("checks", "dcc_version", "block")
    version = engine.new_work_version(shot["work"].id, handler)
    scene = _scene(fps=24.0, dcc_version="2025")
    found = engine.preflight(version.id, scene)
    assert [(f.key, f.blocking) for f in found] == [("fps", False), ("dcc_version", True)]
    saved = version.body["dcc_version"]
    older = _scene(dcc_version=str(int(version_numbers(saved)[0]) - 1))
    keys = [f.key for f in engine.preflight(shot["work"].id, older, "open")]
    assert "work_dcc_version" in keys
