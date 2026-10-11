from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

import pytest

from tik_manager5.relay.client import RelayClient
from tik_relay.server import RelayServer, make_server


@dataclass
class RunningRelay:
    server: RelayServer
    thread: threading.Thread
    db_path: Path

    @property
    def url(self) -> str:
        return self.server.url

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)
        self.server.db.close()


def start_relay(db_path: Path, port: int = 0) -> RunningRelay:
    server = make_server(db_path, "127.0.0.1", port)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    return RunningRelay(server, thread, db_path)


@pytest.fixture
def relay(tmp_path):
    running = start_relay(tmp_path / "relay.sqlite3")
    yield running
    running.stop()


@pytest.fixture
def project_secret(relay):
    """(project id, secret) of a project registered with the relay."""
    return "proj-1", relay.server.db.add_project("proj-1", "Demo")


@pytest.fixture
def client(relay, project_secret):
    project_id, secret = project_secret
    return RelayClient(relay.url, project_id, secret, timeout=5)
