"""``tik_bridge.batch`` (TM5-109): what ``tik publish`` runs inside mayapy or hython."""

from __future__ import annotations

import json

from tik_bridge import batch
from tik_bridge.session import Session

from .conftest import FakeHandler
from .test_session import start


def _result(capsys) -> dict:
    lines = [x for x in capsys.readouterr().out.splitlines() if x.startswith(batch.RESULT_PREFIX)]
    return json.loads(lines[-1][len(batch.RESULT_PREFIX) :])


def test_publish_opens_the_scene_and_publishes_it(project, handler, capsys):
    session = Session(project["engine"], handler, launcher=lambda *a: None, hub_finder=lambda: None)
    saved = start(session, project).work_version
    fresh = FakeHandler()  # the batch Python starts with nothing open
    argv = ["publish", "--project", str(project["root"]), "--work-version", saved.id]
    code = batch.main(argv + ["--notes", "farm", "--user", "arda"], handler=fresh)
    result = _result(capsys)
    assert code == 0, result
    assert result["ok"] and result["number"] == 1 and result["dcc"] == fresh.name
    assert fresh.scene.endswith(saved.body["scene_path"].split("/")[-1])
    pv = project["engine"].get(result["publish_version_id"])
    assert pv.body["notes"] == "farm" and pv.body["work_version_id"] == saved.id


def test_a_publish_without_dcc_opens_the_project_once(project, handler, capsys, monkeypatch):
    """With no ``--dcc`` the work's DCC is read from the project, from the same engine the
    publish then goes on with: one full read of the share, not two."""
    from tik_bridge import session as session_module

    session = Session(project["engine"], handler, launcher=lambda *a: None, hub_finder=lambda: None)
    saved = start(session, project).work_version
    opened = []
    real_open = session_module.open_engine

    def counting_open(*args, **kwargs):
        opened.append(args)
        return real_open(*args, **kwargs)

    fresh = FakeHandler()
    monkeypatch.setattr(session_module, "open_engine", counting_open)
    monkeypatch.setattr(batch, "start_dcc", lambda dcc: lambda: None)
    monkeypatch.setattr(batch, "_handler", lambda dcc, spec: fresh)
    argv = ["publish", "--project", str(project["root"]), "--work-version", saved.id]
    code = batch.main(argv + ["--user", "arda"])
    result = _result(capsys)
    assert code == 0, result
    assert result["ok"] and result["dcc"] == fresh.name and len(opened) == 1


def test_blender_arguments_come_after_the_double_dash(project, handler, capsys):
    session = Session(project["engine"], handler, launcher=lambda *a: None, hub_finder=lambda: None)
    saved = start(session, project).work_version
    argv = ["-b", "--python", "batch.py", "--", "publish", "--project", str(project["root"])]
    assert batch.main(argv + ["--work-version", saved.id], handler=FakeHandler()) == 0
    assert _result(capsys)["ok"]


def test_a_crash_before_the_publish_says_it_could_not_start(project, capsys):
    argv = ["publish", "--project", str(project["root"]), "--work-version", "nope"]
    assert batch.main(argv, handler=FakeHandler()) == 2
    result = _result(capsys)
    assert not result["ok"] and "nope" in result["message"]


def test_an_unknown_named_workflow_fails_the_publish(project, handler, capsys):
    session = Session(project["engine"], handler, launcher=lambda *a: None, hub_finder=lambda: None)
    saved = start(session, project).work_version
    argv = ["publish", "--project", str(project["root"]), "--work-version", saved.id]
    assert batch.main(argv + ["--workflow", "no_such_flow"], handler=FakeHandler()) == 1
    assert "no_such_flow" in _result(capsys)["message"]
