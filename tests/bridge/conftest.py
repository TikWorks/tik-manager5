from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from tik_bridge.handlers.base import DccHandler
from tik_bridge.session import Session, open_engine


class FakeHandler(DccHandler):
    """A DCC whose scene is a text file and whose stamps live in a dict."""

    name = "maya"
    formats = [".ma", ".mb"]
    thumbnails_enabled = True

    def __init__(self, content: str = "scene"):
        self.content = content
        self.scene: str | None = None
        self.modified = False
        self.stamps: dict[str, tuple[str, int]] = {}
        self.saves: list[tuple[str, str]] = []
        self.ingest_notes: dict[str, dict] = {}
        self.selected: list = []
        self.removed: list[str] = []
        self.repathed: list[tuple[str, str]] = []
        self.repathed_to: list[str] = []
        self.input_paths: list[str] = []
        #: What is "selected" for Export Selection as Work.
        self.picked: list[str] = []

    def get_dcc_version(self) -> str:
        return "2025"

    def _save_as(self, abs_path: str) -> str:
        Path(abs_path).write_text(self.content)
        self.scene = os.path.abspath(abs_path)
        self.modified = False
        self.saves.append(("save_as", abs_path))
        return abs_path

    def _save(self, abs_path: str) -> None:
        Path(abs_path).write_text(self.content + " (saved)")
        self.modified = False
        self.saves.append(("save", abs_path))

    def selection_count(self) -> int:
        return len(self.picked)

    def _save_selection(self, abs_path: str) -> str:
        Path(abs_path).write_text("selection: " + ", ".join(self.picked))
        self.saves.append(("save_selection", abs_path))
        return abs_path

    def _capture_thumbnail(self, abs_path: str, width: int, height: int) -> bool:
        Path(abs_path).write_bytes(b"\xff\xd8jpg")
        return True

    def open(self, abs_path: str, force: bool = True) -> None:
        self.scene = os.path.abspath(abs_path)
        self.modified = False

    def is_modified(self) -> bool:
        return self.modified

    def current_scene(self) -> str | None:
        return self.scene

    def ingest(self, abs_path: str, publish_version_id: str, number: int, mode="import"):
        """The handler's own Import / Reference: one node, stamped."""
        stem = Path(abs_path).stem
        node = stem + ("RN" if mode == "reference" else "_import")
        self.stamps[node] = (publish_version_id, int(number))
        return [node]

    def iter_input_stamps(self):
        for node, (publish_version_id, number) in self.stamps.items():
            yield publish_version_id, number, node

    def write_input_stamp(self, node, publish_version_id: str, number: int) -> None:
        self.stamps[str(node)] = (publish_version_id, int(number))

    def read_input_paths(self) -> list[str]:
        return list(self.input_paths)

    def write_ingest_info(self, node, info) -> None:
        self.ingest_notes[str(node)] = dict(info)

    def ingest_info(self, node) -> dict:
        return dict(self.ingest_notes.get(str(node), {}))

    def select_nodes(self, nodes) -> None:
        self.selected = list(nodes)

    def remove_input(self, node) -> None:
        self.stamps.pop(str(node))
        self.ingest_notes.pop(str(node), None)
        self.removed.append(str(node))

    def replace_input(self, node, abs_path: str) -> bool:
        if not str(node).endswith("RN"):  # only "references" repath in place
            return False
        self.repathed.append((str(node), os.path.basename(abs_path)))
        self.repathed_to.append(str(abs_path))
        return True


class FakeHubs:
    """The hubs a test's DCC menu started (``session.spawn_hub``), never real processes:
    a machine with PySide6 would otherwise open real hub windows mid-test."""

    def __init__(self):
        self.started: list[tuple[list, dict]] = []
        self.running = True

    def spawn(self, args, env, on_failure=None):
        self.started.append((list(args), dict(env)))
        return SimpleNamespace(poll=lambda: None if self.running else 0)

    def dialogs(self) -> list[str]:
        """The ``--dialog`` of each hub started."""
        return [a[a.index("--dialog") + 1] for a, _env in self.started if "--dialog" in a]


@pytest.fixture(autouse=True)
def hubs(request, monkeypatch):
    if request.module.__name__.endswith("test_session"):  # tests the real spawn
        yield None
        return
    from tik_bridge import session as session_module

    fake = FakeHubs()
    monkeypatch.setattr(session_module, "spawn_hub", fake.spawn)
    monkeypatch.setattr(session_module, "find_hub_command", lambda: ["tik-hub"])
    monkeypatch.delenv("TIK_HUB_COMMAND", raising=False)
    yield fake


@pytest.fixture
def project(tmp_path):
    """A FileStore project: Demo / SEQ01 / SH010 / anim task with the Animation category."""
    engine = open_engine(str(tmp_path), user="arda")
    proj = engine.create_project("Demo")
    seq = engine.create_subproject(proj.id, "SEQ01", "sequence")
    shot = engine.create_subproject(seq.id, "SH010", "shot")
    task = engine.create_task(shot.id, "anim", ["Animation"])
    (category,) = engine.children(task.id, "category")
    # Lists no validations or extracts: a publish runs every plugin loaded (tests that
    # need TM4's category contract set it).
    engine.set_setting("categories", "Animation", {"type": "shot"})
    return {
        "root": tmp_path,
        "engine": engine,
        "task": task,
        "category": category,
        "shot": shot,
    }


@pytest.fixture
def handler():
    return FakeHandler()


@pytest.fixture
def session(project, handler):
    return Session(
        project["engine"], handler, launcher=lambda args, env: None, hub_finder=lambda: None
    )
