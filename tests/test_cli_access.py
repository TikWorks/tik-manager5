"""``tik access`` and ``tik studio recover-owner`` (TM5-124)."""

from __future__ import annotations

import json

from tik_manager5.cli import main
from tik_manager5.engine import identity as identity_module
from tik_manager5.engine.settings import UserSettings


def _run(capsys, *argv):
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out, err


def test_roles_grants_mode_and_recovery(tmp_path, capsys, monkeypatch):
    login = {"login": "arda"}
    monkeypatch.setattr(identity_module, "os_login", lambda: login["login"])
    studio = tmp_path / "x_common"
    studio.mkdir()
    _run(capsys, "studio", "init", studio, "--name", "Studio X")
    UserSettings.load().set("general", "studio_folder", str(studio))
    _run(capsys, "people", "add", "Anil", "--login", "anil")
    root = tmp_path / "show"
    _run(capsys, "init", root, "--name", "Show")
    _run(capsys, "create", "subproject", root, "Shots/SQ010", "--type", "sequence")
    _run(capsys, "create", "subproject", root, "Shots/SQ020", "--type", "sequence")

    code, out, _ = _run(capsys, "access", "show")
    assert "Guardrails: prevents mistakes, not a lock" in out and "Owner on Studio" in out
    code, out, _ = _run(
        capsys, "access", "grant", "anil", "lead", "--project", root, "--at", "Shots/SQ010"
    )
    assert code == 0, out
    # --at without --project must not fall back to a studio-wide grant or revoke
    for argv in (("grant", "anil", "admin"), ("revoke", "anil")):
        code, _, err = _run(capsys, "access", *argv, "--at", "Shots/SQ010")
        assert code == 1 and "--at needs --project" in err
    code, out, _ = _run(capsys, "access", "show", "--json")
    anils = [g for g in json.loads(out)["grants"] if g["name"] == "Anil"]
    assert anils and all(g["where"] != "Studio" for g in anils), anils
    login["login"] = "anil"
    code, out, _ = _run(
        capsys, "access", "can", "create_task", "--project", root, "--at", "Shots/SQ010"
    )
    assert code == 0 and out.startswith("yes")
    code, out, _ = _run(
        capsys, "access", "can", "create_task", "--project", root, "--at", "Shots/SQ020"
    )
    assert code == 1 and "needs Lead" in out and "Ask arda" in out
    code, _, err = _run(
        capsys, "create", "task", root, "Shots/SQ020/Layout", "--categories", "Layout"
    )
    assert code == 1 and "needs Lead" in err
    code, _, err = _run(capsys, "access", "mode", "open")
    assert code == 1 and "needs Admin" in err
    login["login"] = "arda"
    code, out, _ = _run(capsys, "access", "preview", "--mode", "enforced")
    assert "loses" in out
    code, out, _ = _run(capsys, "access", "show", "--project", root, "--json")
    shown = json.loads(out)
    assert {g["where"] for g in shown["grants"]} >= {"Studio", "SQ010"}

    # Every owner is gone (pretend): IT recovers one, and it stays visible until acknowledged.
    code, out, _ = _run(
        capsys, "studio", "recover-owner", studio, "--principal", "anil", "--reason", "Arda left"
    )
    assert code == 0 and "acknowledge" in out
    grant_id = out.strip().split()[-1]
    code, out, _ = _run(capsys, "access", "show")
    assert "WARNING:  owner recovered" in out
    code, _, _ = _run(capsys, "access", "acknowledge", grant_id)
    code, out, _ = _run(capsys, "access", "show")
    assert "WARNING" not in out
