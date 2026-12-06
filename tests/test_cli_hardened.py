"""``tik studio check`` and ``tik access acl-plan``: the hardened studio folder (TM5-125)."""

from __future__ import annotations

from tik_manager5.cli import main
from tik_manager5.commands import studio as studio_command
from tik_manager5.engine import identity as identity_module
from tik_manager5.engine.grants import Grants
from tik_manager5.engine.people import People
from tik_manager5.engine.settings import Studio, UserSettings


def _run(capsys, *argv):
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out, err


def test_check_says_protected_only_when_a_write_is_refused(tmp_path, capsys, monkeypatch):
    login = {"login": "arda"}
    monkeypatch.setattr(identity_module, "os_login", lambda: login["login"])
    folder = tmp_path / "x_common"
    folder.mkdir()
    studio = Studio.init(folder, "Studio X", identity_module.login_principal())
    UserSettings.load().set("general", "studio_folder", str(folder))
    (folder / "plugins").mkdir()
    adam = People(studio).add("Adam", logins=["adam"])
    Grants(studio).set_role(adam.id, "artist")

    # The owner can write: that proves nothing.
    code, out, _ = _run(capsys, "studio", "check")
    assert code == 2 and "Not proven" in out and "as an artist" in out
    assert "writable" in out and "missing" in out  # templates/ and workflows/ do not exist
    # An artist who can write: not protected, and how to fix it.
    login["login"] = "adam"
    code, out, _ = _run(capsys, "studio", "check")
    assert code == 1 and "NOT protected" in out and "tik access acl-plan" in out
    # The file server refuses the artist's writes: protected.
    monkeypatch.setattr(studio_command, "_probe", lambda _folder: False)
    code, out, _ = _run(capsys, "studio", "check")
    assert code == 0 and "Protected: Adam cannot write the studio folder." in out
    assert not list(folder.rglob(".tik-probe-*"))


def test_acl_plan_prints_both_platforms(tmp_path, capsys):
    code, out, _ = _run(
        capsys, "access", "acl-plan", "--studio", tmp_path / "x", "--admins", "STUDIOX\\leads"
    )
    assert code == 0
    assert (
        'icacls "' in out and "STUDIOX\\leads:(OI)(CI)F" in out and "tik-artists:(OI)(CI)RX" in out
    )
    assert 'chmod -R u=rwX,g=rwX,o=rX "' in out and "tik studio check" in out
