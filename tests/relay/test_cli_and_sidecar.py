"""``tik relay`` and the sidecar's ``relay.status``."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from tik_manager5.cli import main
from tik_manager5.core.ids import new_id
from tik_manager5.engine import Principal
from tik_manager5.relay.client import RelayClient
from tik_manager5.sidecar.api import Dispatcher, SidecarApi
from tik_manager5.store.memory import MemoryBackend, MemoryStore

from .test_numbering import _closed_port_url


def _run(capsys, *argv):
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out, err


def _project_id(root: Path) -> str:
    from tik_manager5.engine import Engine

    engine = Engine.open(root, Principal("reader"), host="ws")
    return engine.index.records("project")[0].id


def test_cli_add_use_status_offline_disable(tmp_path, capsys, relay):
    root = tmp_path / "show"
    assert _run(capsys, "init", root, "--name", "Show")[0] == 0
    db = relay.db_path

    from tik_relay.cli import main as relay_main

    code = relay_main(["add-project", str(root), "--db", str(db), "--name", "Show"])
    out, _ = capsys.readouterr()
    assert code == 0
    secret = out.splitlines()[1].strip()
    project_id = _project_id(root)
    assert relay.server.db.secret(project_id) == secret

    code, out, _ = _run(capsys, "relay", "status", root)
    assert code == 0 and "no relay" in out

    code, out, err = _run(capsys, "relay", "use", root, "--secret", "wrong")
    assert code == 1 and "has no relay yet" in err

    code, out, _ = _run(capsys, "relay", "use", root, "--url", relay.url, "--secret", secret)
    assert code == 0 and "State:  connected" in out and relay.url in out

    code, out, _ = _run(capsys, "relay", "status", root, "--json")
    assert json.loads(out) == {
        "configured": True,
        "url": relay.url,
        "state": "connected",
        "message": f"Version numbers come from the relay at {relay.url}.",
    }

    code, out, _ = _run(capsys, "relay", "offline", root, "on")
    assert code == 0 and "State:  offline" in out
    assert _run(capsys, "relay", "offline", root, "off")[0] == 0

    secret_file = tmp_path / "secret.txt"
    secret_file.write_text("wrong\n", encoding="utf-8")
    code, out, _ = _run(capsys, "relay", "use", root, "--secret-file", secret_file)
    assert code == 0 and "State:  rejected" in out
    assert _run(capsys, "relay", "status", root)[0] == 1

    code, out, _ = _run(capsys, "relay", "disable", root)
    assert code == 0 and "claim files again" in out
    assert "no relay" in _run(capsys, "relay", "status", root)[1]


def test_run_relay_remove_project(tmp_path, capsys):
    from tik_relay.cli import main as relay_main
    from tik_relay.server import RelayDb

    db = tmp_path / "relay.sqlite3"
    assert relay_main(["add-project", "p", "--db", str(db)]) == 0
    capsys.readouterr()
    assert relay_main(["remove-project", "p", "--db", str(db)]) == 0
    assert "can no longer use this relay" in capsys.readouterr().out
    relay_db = RelayDb(db)
    assert relay_db.secret("p") is None
    relay_db.close()
    assert relay_main(["remove-project", "p", "--db", str(db)]) == 1
    assert "not on this relay" in capsys.readouterr().err


def test_cli_status_reports_an_unreachable_relay(tmp_path, capsys):
    root = tmp_path / "show"
    _run(capsys, "init", root, "--name", "Show")
    url = _closed_port_url()
    code, out, _ = _run(capsys, "relay", "use", root, "--url", url, "--secret", "s")
    assert code == 0 and "State:  unreachable" in out and "is not answering" in out
    assert _run(capsys, "relay", "status", root)[0] == 1


def test_run_relay_serve_runs_a_relay(tmp_path):
    db = tmp_path / "relay.sqlite3"
    run_relay = Path(__file__).resolve().parents[2] / "relay" / "run_relay.py"
    proc = subprocess.Popen(
        [
            sys.executable,
            str(run_relay),
            "serve",
            "--db",
            str(db),
            "--port",
            "0",
            "--quiet",
        ],  # fmt: skip
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        first = proc.stdout.readline().strip()
        if not first:  # it exited: say why instead of an empty assertion
            proc.wait(10)
            raise AssertionError(proc.stderr.read())
        assert first.startswith("Tik relay listening on http://127.0.0.1:"), first
        url = first.rsplit(" ", 1)[-1]
        from tik_relay.server import RelayDb

        secret = RelayDb(db).add_project("p")
        client = RelayClient(url, "p", secret)
        stream = new_id()
        assert [client.claim(stream, "t") for _ in range(2)] == [1, 2]
    finally:
        proc.terminate()
        proc.wait(10)


def test_sidecar_relay_status(tmp_path, relay):
    backend = MemoryBackend()
    api = SidecarApi(
        Principal("arda"), store_factory=lambda root, actor: MemoryStore(actor, backend), host="ws"
    )
    rpc = Dispatcher(api)
    handle = rpc.call("project.open", {"project_root": str(tmp_path)})["handle"]
    assert rpc.call("relay.status", {"handle": handle})["state"] == "off"  # no project yet
    project = rpc.call("create.project", {"handle": handle, "name": "Demo"})
    off = rpc.call("relay.status", {"handle": handle})
    assert off == {"configured": False, "url": None, "state": "off", "message": ""}

    rpc.call(
        "annotations.set",
        {"handle": handle, "target_id": project["id"], "field": "relay", "value": relay.url},
    )
    assert rpc.call("relay.status", {"handle": handle})["state"] == "no_secret"

    from tik_manager5.relay.local import LocalRelaySettings

    LocalRelaySettings().set_secret(project["id"], relay.server.db.add_project(project["id"]))
    status = rpc.call("relay.status", {"handle": handle})
    assert status["state"] == "connected" and status["url"] == relay.url

    relay.stop()
    status = rpc.call("relay.status", {"handle": handle})
    assert status["state"] == "unreachable" and "is not answering" in status["message"]


def test_new_secrets_can_follow_secret_on_the_command_line(tmp_path):
    from tik_relay.server import RelayDb

    db = RelayDb(tmp_path / "relay.sqlite3")
    secrets = [db.add_project(f"p{i}") for i in range(50)]
    assert all(s[0] != "-" and int(s, 16) >= 0 for s in secrets)  # argparse reads "-x" as an option
