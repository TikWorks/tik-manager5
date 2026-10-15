"""A project made from a tracker project (TM5-142): the project browser's data, ``tik
tracker new-project``, ``project.create`` with ``tracker``, and category definitions."""

from __future__ import annotations

import base64
import json

import pytest

from tik_manager5.cli import main
from tik_manager5.engine import Engine
from tik_manager5.sidecar.api import Dispatcher, SidecarApi
from tik_manager5.trackers import TrackerNotFound, open_tracker
from tik_manager5.trackers.create import find_project
from tik_manager5.trackers.links import project_link
from tik_manager5.trackers.port import iso_date

from .conftest import ARDA, sync
from .fake_kitsu import PICTURE
from .test_sync import DEFINED


def _run(capsys, *argv):
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out, err


def test_iso_date():
    assert iso_date("2026-09-01T00:00:00") == "2026-09-01"
    assert iso_date("2026-09-01") == "2026-09-01"
    assert iso_date("soon") == iso_date(None) == ""


def test_projects_carry_dates_status_settings_and_pictures(logged_in):
    logged_in.project["has_avatar"] = True
    port = open_tracker("kitsu", logged_in.url)
    port.connect()
    sintel, archive = sorted(port.projects(), key=lambda p: p.name != "Sintel Shorts")
    assert (sintel.start, sintel.end, sintel.closed) == ("2026-09-01", "2027-03-31", False)
    assert dict(sintel.metadata) == {"fps": "24", "resolution": "1920x1080"}
    assert sintel.to_dict()["thumbnail"] is True and port.thumbnail(sintel) == PICTURE
    assert archive.closed and archive.status == "Closed"
    assert port.thumbnail(archive) is None
    assert find_project(port, "sintel shorts").id == sintel.id
    with pytest.raises(TrackerNotFound, match="no project matches 'Nope'"):
        find_project(port, "Nope")


def test_projects_command_hides_closed_ones(capsys, logged_in):
    code, out, _ = _run(capsys, "tracker", "projects", "--url", logged_in.url)
    assert code == 0
    assert "Sintel Shorts  (Open)  2026-09-01 to 2027-03-31" in out
    assert "Archive 2024" not in out and "1 closed project hidden" in out
    code, out, _ = _run(capsys, "tracker", "projects", "--url", logged_in.url, "--all")
    assert "Archive 2024  (Closed)" in out


def test_new_project_command(capsys, logged_in, tmp_path):
    (tmp_path / "shows").mkdir()
    code, out, err = _run(
        capsys, "tracker", "new-project", tmp_path / "shows", "--url", logged_in.url,
        "--project", "Sintel Shorts", "--user", "arda",
    )  # fmt: skip
    assert code == 0, err
    root = tmp_path / "shows" / "Sintel Shorts"
    assert out.splitlines()[0] == (
        f"Created project 'Sintel Shorts' in {root} from Kitsu project 'Sintel Shorts'"
    )
    engine = Engine.open(root, ARDA, host="ws1")
    link = project_link(engine.index, "kitsu")
    assert (link.project_id, link.project_name) == (logged_in.project["id"], "Sintel Shorts")
    project = engine.index.records("project")[0]
    assert engine.metadata(project.id).get("fps") == 24
    categories = engine.settings().section("categories")
    assert {name: categories[name]["type"] for name in DEFINED} == DEFINED
    # The folder is a project now: making it again is refused before anything is written.
    code, _, err = _run(
        capsys, "tracker", "new-project", tmp_path / "shows", "--url", logged_in.url,
        "--project", "Sintel Shorts",
    )  # fmt: skip
    assert code != 0 and "already" in err


def test_a_resync_defines_a_new_task_type_and_keeps_studio_definitions(linked):
    linked.set_setting("categories", "Concept", {"type": "shot", "archived": True})
    first = sync(linked)
    defined = {c.name for c in first.applied if c.op == "define"}
    assert defined == set(DEFINED) - {"Concept"}  # the project already defines it
    assert linked.settings().section("categories")["Concept"]["type"] == "shot"
    again = make_plan(linked)
    assert again.counts()["define"] == 0


def make_plan(engine):
    from .conftest import make_sync

    return make_sync(engine).plan()


def test_project_create_from_a_tracker_and_thumbnails(logged_in, tmp_path):
    logged_in.project["has_avatar"] = True
    rpc = Dispatcher(SidecarApi(ARDA, host="ws1"))
    listed = rpc.call("tracker.projects", {"tracker": "kitsu", "url": logged_in.url})
    sintel = next(p for p in listed["projects"] if p["name"] == "Sintel Shorts")
    assert sintel["thumbnail"] and sintel["start"] == "2026-09-01"
    picture = rpc.call(
        "tracker.thumbnail", {"tracker": "kitsu", "url": logged_in.url, "project_id": sintel["id"]}
    )
    assert base64.b64decode(picture["data"]) == PICTURE
    created = rpc.call(
        "project.create",
        {
            "parent_folder": str(tmp_path),
            "name": sintel["name"],
            "tracker": {"tracker": "kitsu", "url": logged_in.url, "project_id": sintel["id"]},
        },
    )
    assert created["project_root"] == str(tmp_path / "Sintel Shorts")
    assert created["sync"]["failed"] == [] and created["sync"]["applied"] == 32
    assert json.dumps(created)  # plain JSON all the way down
