"""``tik tracker login | projects | link | status | sync | push | unlink`` against the fake."""

from __future__ import annotations

import io
import json

from tik_manager5.cli import main
from tik_manager5.trackers.credentials import load_credentials

from .fake_kitsu import LOGIN, PASSWORD


def _run(capsys, *argv, stdin=None, monkeypatch=None):
    if stdin is not None:
        monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out, err


def _show(tmp_path, capsys):
    root = tmp_path / "show"
    _run(capsys, "init", root, "--name", "Show")
    return root


def test_the_whole_journey(tmp_path, capsys, monkeypatch, fake, tracker_config):
    root = _show(tmp_path, capsys)
    code, out, err = _run(
        capsys,
        "tracker",
        "login",
        "--url",
        fake.url,
        "--login",
        LOGIN,
        "--password-stdin",
        stdin=PASSWORD + "\n",
        monkeypatch=monkeypatch,
    )
    assert code == 0, err
    assert out.splitlines() == [
        f"Logged in to Kitsu at {fake.url} as Arda Kutlu",
        "Kept the session, never the password, in trackers.json, readable by you only "
        f"({tracker_config})",
        "Note: This computer has no secret store (Windows DPAPI, the macOS Keychain or a "
        "Linux Secret Service with secret-tool), so the session token is kept in "
        "trackers.json, readable by you only.",
    ]
    assert load_credentials("kitsu", fake.url).login == LOGIN
    assert PASSWORD not in tracker_config.read_text()

    code, out, _ = _run(capsys, "tracker", "projects", "--url", fake.url)
    assert code == 0 and "Sintel Shorts  (Open)" in out

    code, out, _ = _run(capsys, "tracker", "status", root)
    assert out.startswith("Not linked to a production tracker (Kitsu, ftrack, Flow).")

    code, out, err = _run(
        capsys,
        "tracker", "link", root, "--url", fake.url, "--project", "sintel shorts",
        "--status", "waiting for approval",
    )  # fmt: skip
    assert code == 0, err
    assert out.splitlines()[0] == (
        f"Linked to Kitsu project 'Sintel Shorts' at {fake.url} "
        "(publish comments on, status Waiting For Approval)"
    )

    code, out, _ = _run(capsys, "tracker", "sync", root, "--dry-run")
    assert code == 0
    lines = out.splitlines()
    assert lines[1] == "Would change: 27 new, 0 linked, 0 updated, 5 categories defined"
    assert "  + task       Assets/Character/Hero  (New task from Kitsu asset 'Hero')" in lines
    assert lines[-1] == "Dry run: nothing was written. Run without --dry-run to apply."
    assert any(line.startswith("  ! Assets/Prop/Old Tree:") for line in lines)

    code, out, _ = _run(capsys, "tracker", "sync", root)
    assert (
        code == 0
        and out.splitlines()[1] == "Changed: 27 new, 0 linked, 0 updated, 5 categories defined"
    )
    code, out, _ = _run(capsys, "tracker", "sync", root, "--json")
    assert code == 0 and json.loads(out)["counts"] == {
        "create": 0,
        "link": 0,
        "update": 0,
        "define": 0,
    }

    code, out, _ = _run(capsys, "tracker", "status", root, "--check")
    assert code == 0
    assert out.splitlines() == [
        f"Kitsu: project 'Sintel Shorts' at {fake.url}",
        f"  login: {LOGIN} from a session kept in trackers.json, readable by you only "
        f"({tracker_config})",
        "  linked: 5 subprojects, 8 tasks, 12 categories",
        "  publish comments: on, sets status Waiting For Approval; waiting to be posted: 0",
        "  connection: ok, logged in as Arda Kutlu",
    ]

    code, out, _ = _run(capsys, "tracker", "push", root)
    assert (code, out.strip()) == (0, "Nothing waits to be posted.")

    code, out, _ = _run(capsys, "tracker", "unlink", root)
    assert code == 0 and out.startswith("Unlinked from Kitsu")
    code, out, err = _run(capsys, "tracker", "sync", root)
    assert code == 1 and "not linked to Kitsu" in err


def test_errors_read_well(tmp_path, capsys, monkeypatch, fake, closed_port):
    root = _show(tmp_path, capsys)
    code, _, err = _run(
        capsys,
        "tracker", "login", "--url", fake.url, "--login", LOGIN, "--password-stdin",
        stdin="wrong\n", monkeypatch=monkeypatch,
    )  # fmt: skip
    assert code == 1 and "wrong login or password" in err
    code, _, err = _run(capsys, "tracker", "projects", "--url", fake.url)
    assert code == 1 and "No Kitsu login" in err
    monkeypatch.setenv("TIK_KITSU_LOGIN", LOGIN)
    monkeypatch.setenv("TIK_KITSU_PASSWORD", PASSWORD)
    code, _, err = _run(capsys, "tracker", "link", root, "--url", fake.url, "--project", "Nope")
    assert code == 1 and "no project matches 'Nope'" in err
    # One fetch of the project list covers the exact, the case-blind match and the message.
    assert fake.requests.count(("GET", "/api/data/projects")) == 1
    down = f"http://127.0.0.1:{closed_port}"
    code, _, err = _run(capsys, "tracker", "link", root, "--url", down, "--project", "x")
    assert code == 1 and "Could not reach Kitsu" in err
