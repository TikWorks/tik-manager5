"""Building a served project's host: one slow or unreachable project never holds up the
others, a project is built once however many requests race for it, and a failed build is
tried again."""

from __future__ import annotations

import threading

import pytest

from tik_gateway import service as service_module
from tik_gateway.db import GatewayDb
from tik_gateway.service import GatewayError, GatewayService


class _FakeHost:
    def __init__(self, row):
        self.row = row


@pytest.fixture
def gateway(tmp_path):
    db = GatewayDb(tmp_path / "g.sqlite3")
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        db.add_project(name, str(tmp_path / name), str(tmp_path / name))
    yield GatewayService(db, tmp_path / "data")
    db.close()


def test_a_slow_project_build_does_not_block_another_project(gateway, monkeypatch):
    release = threading.Event()
    started = threading.Event()
    built: list[str] = []

    def build(row):
        built.append(row.project_id)
        if row.project_id == "a":
            started.set()
            assert release.wait(5)
        return _FakeHost(row)

    monkeypatch.setattr(service_module, "ProjectHost", build)
    hosts: list = []
    threads = [threading.Thread(target=lambda: hosts.append(gateway.host("a"))) for _ in range(3)]
    for thread in threads:
        thread.start()
    assert started.wait(5)

    done = threading.Event()
    other: list = []

    def build_b():
        other.append(gateway.host("b"))
        done.set()

    threading.Thread(target=build_b).start()
    assert done.wait(5), "project b waited on project a's build"
    assert other[0].row.project_id == "b"

    release.set()
    for thread in threads:
        thread.join(5)
    assert len(hosts) == 3 and all(h is hosts[0] for h in hosts)
    assert built.count("a") == 1  # the racing requests share one build
    assert gateway.host("a") is hosts[0]


def test_a_failed_build_is_not_cached(gateway, monkeypatch):
    calls: list[str] = []

    def unreachable(row):
        calls.append(row.project_id)
        raise GatewayError(500, "internal", "not reachable")

    monkeypatch.setattr(service_module, "ProjectHost", unreachable)
    for _ in range(2):
        with pytest.raises(GatewayError):
            gateway.host("a")
    assert calls == ["a", "a"]

    monkeypatch.setattr(service_module, "ProjectHost", _FakeHost)
    assert gateway.host("a").row.project_id == "a"


def test_an_unknown_project_is_refused(gateway):
    with pytest.raises(GatewayError) as error:
        gateway.host("nope")
    assert error.value.status == 401
