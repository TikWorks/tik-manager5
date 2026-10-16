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
    monkeypatch.setattr(identity_module, "os_login", lambda: "anil")
    monkeypatch.setenv("USERNAME", "mallory")
    studio = tmp_path / "x_common"
    studio.mkdir()
    code, _, err = _run(capsys, "people", "list")
    assert code == 1 and "no studio folder" in err
    _run(capsys, "studio", "init", studio, "--name", "Studio X")
    UserSettings.load().set("general", "studio_folder", str(studio))
    code, out, _ = _run(capsys, "people", "whoami", "--json")
    assert json.loads(out)["principal"]["id"] == "login:anil"
    assert json.loads(out)["source"] == "newcomer"
    code, out, _ = _run(capsys, "people", "add", "Anil Yilmaz", "--email", "anil@x.studio")
    assert code == 0 and "no login" in out
    code, out, _ = _run(capsys, "people", "bind", "Anil Yilmaz", "ANIL")
    assert code == 0 and "anil" in out
    code, out, _ = _run(capsys, "people", "whoami")
    assert "You:      Anil Yilmaz" in out and "bound to this studio person" in out
    code, _, err = _run(capsys, "people", "add", "anil yilmaz")
    assert code == 1 and err
    _run(capsys, "people", "rename", "anil", "Anil Y.")
    code, out, _ = _run(capsys, "people", "list", "--json")
    (person,) = json.loads(out)
    assert person["name"] == "Anil Y." and person["logins"] == ["anil"]
    code, out, _ = _run(capsys, "people", "deactivate", "Anil Y.")
    assert "Anil Y. (inactive)" in out
    code, out, _ = _run(capsys, "people", "whoami", "--json")
    assert json.loads(out)["source"] == "newcomer"
    code, out, _ = _run(capsys, "people", "reactivate", "Anil Y.")
    assert code == 0 and "inactive" not in out
    code, out, _ = _run(capsys, "people", "unbind", person["id"], "anil")
    assert "no login" in out
