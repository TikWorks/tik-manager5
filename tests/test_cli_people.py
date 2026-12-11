"""``tik people`` (TM5-123)."""

from __future__ import annotations

import json

from tik_manager5.cli import main
from tik_manager5.engine import identity as identity_module
from tik_manager5.engine.settings import UserSettings


def _run(capsys, *argv):
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out, err


def test_people_add_bind_rename_deactivate_and_whoami(tmp_path, capsys, monkeypatch):
    login = {"login": "arda"}
    monkeypatch.setattr(identity_module, "os_login", lambda: login["login"])
    monkeypatch.setenv("USERNAME", "mallory")
    studio = tmp_path / "x_common"
    studio.mkdir()
    code, _, err = _run(capsys, "people", "list")
    assert code == 1 and "no studio folder" in err
    _run(capsys, "studio", "init", studio, "--name", "Studio X")
    UserSettings.load().set("general", "studio_folder", str(studio))
    code, out, _ = _run(capsys, "people", "whoami")
    assert "You:      arda" in out and "bound to this studio person" in out
    login["login"] = "adam"
    code, out, _ = _run(capsys, "people", "whoami", "--json")
    assert json.loads(out)["principal"]["id"] == "login:adam"
    assert json.loads(out)["source"] == "newcomer"
    code, _, err = _run(capsys, "people", "add", "Adam Young")
    assert code == 1 and "needs Admin" in err  # a newcomer adds nobody
    login["login"] = "arda"
    code, out, _ = _run(capsys, "people", "add", "Adam Young", "--email", "adam@x.studio")
    assert code == 0 and "no login" in out
    code, out, _ = _run(capsys, "people", "bind", "Adam Young", "ADAM")
    assert code == 0 and "adam" in out
    login["login"] = "adam"
    code, out, _ = _run(capsys, "people", "whoami")
    assert "You:      Adam Young" in out and "bound to this studio person" in out
    login["login"] = "arda"
    code, _, err = _run(capsys, "people", "add", "adam young")
    assert code == 1 and err
    _run(capsys, "people", "rename", "adam", "Adam Y.")
    code, out, _ = _run(capsys, "people", "list", "--json")
    person = next(p for p in json.loads(out) if p["name"] == "Adam Y.")
    assert person["logins"] == ["adam"]
    code, out, _ = _run(capsys, "people", "deactivate", "Adam Y.")
    assert "Adam Y. (inactive)" in out
    login["login"] = "adam"
    code, out, _ = _run(capsys, "people", "whoami", "--json")
    assert json.loads(out)["source"] == "newcomer"
    login["login"] = "arda"
    code, out, _ = _run(capsys, "people", "reactivate", "Adam Y.")
    assert code == 0 and "inactive" not in out
    # reactivate finds a login or name typed in another case, as deactivate does
    for ref in ("ADAM", "adam y."):
        _run(capsys, "people", "deactivate", "Adam Y.")
        code, out, err = _run(capsys, "people", "reactivate", ref)
        assert code == 0 and "inactive" not in out, err
    code, out, _ = _run(capsys, "people", "unbind", person["id"], "adam")
    assert "no login" in out
    code, _, err = _run(capsys, "people", "deactivate", "arda")
    assert code == 1 and "themselves" in err
