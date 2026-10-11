"""A running gateway serving a studio project with one external seat invited."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

import pytest

from tik_gateway.cli import main as gateway_main
from tik_gateway.server import GatewayServer, make_server
from tik_gateway.service import Settings
from tik_manager5.seats import GatewayClient, decode_invitation


@dataclass
class RunningGateway:
    server: GatewayServer
    thread: threading.Thread
    db_path: Path

    @property
    def url(self) -> str:
        return self.server.url

    @property
    def db(self):
        return self.server.db

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)
        self.server.db.close()


def start_gateway(db_path: Path, settings: Settings | None = None) -> RunningGateway:
    server = make_server(db_path, "127.0.0.1", 0, settings=settings)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    return RunningGateway(server, thread, db_path)


@pytest.fixture
def gateway(tmp_path):
    running = start_gateway(tmp_path / "gateway.sqlite3")
    yield running
    running.stop()


def run_gateway_cli(capsys, *argv) -> tuple[int, str, str]:
    code = gateway_main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out, err


def invitation_from(out: str) -> str:
    return next(line for line in out.splitlines() if line.startswith("tik-invite:"))


@pytest.fixture
def served(studio, gateway, capsys):
    """The studio's project added to the gateway: (studio, gateway)."""
    code, out, err = run_gateway_cli(
        capsys, "add-project", studio.root, "--db", gateway.db_path, "--url", gateway.url
    )
    assert code == 0, err
    return studio, gateway


@pytest.fixture
def invite(served, capsys):
    """Invite a seat to tasks; returns (seat id, invitation)."""

    def make(*tasks: str, name: str = "Bob Freelance") -> tuple[str, str]:
        project, gateway = served
        args = ["invite", project.root, "--db", gateway.db_path, "--name", name]
        for task in tasks:
            args += ["--task", task]
        code, out, err = run_gateway_cli(capsys, *args)
        assert code == 0, err
        seat_id = out.split()[1]
        return seat_id, invitation_from(out)

    return make


@pytest.fixture
def joined(invite, served):
    """A client joined as a seat on Shots/SH010/anim: (seat id, client)."""
    seat_id, invitation = invite("Shots/SH010/anim")
    url, token = decode_invitation(invitation)
    client = GatewayClient(url)
    client.join(token)
    return seat_id, client
