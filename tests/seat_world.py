"""A studio project with an external seat assigned to one task (decision 0007).

Loaded for every test as a pytest plugin (``tests/conftest.py``): the ``studio`` and
``plugin_dir`` fixtures serve the inbox and gateway tests.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from tik_manager5.core.records import Record
from tik_manager5.engine import Engine, Principal
from tik_manager5.engine.seats import SeatPolicy
from tik_manager5.store.fs import FileStore

ARDA = Principal("arda", "Arda", "user")


@dataclass
class UploadedFile:
    """A scene handler that "saves" by copying a file: what the gateway does with an upload."""

    source: Path
    name: str = "blender"
    formats: tuple[str, ...] = (".blend",)
    stamps: tuple[str, ...] = ()

    def version(self) -> str:
        return "4.2"

    def save_as(self, path) -> str:
        Path(path).write_bytes(self.source.read_bytes())
        return str(path)

    def save(self, path=None) -> None:
        Path(path).write_bytes(self.source.read_bytes())

    def thumbnail(self, path, width, height):
        return None

    def read_input_stamps(self) -> list[str]:
        return list(self.stamps)


@dataclass
class Studio:
    root: Path
    engine: Engine
    project: Record
    shot: Record
    anim: Record
    lighting: Record
    rig_pv: Record
    other_pv: Record
    seat: Record
    assignment: Record

    def seat_engine(self) -> Engine:
        principal = Principal(self.seat.id, self.seat.body["name"], "external")
        store = FileStore(self.root / ".tik", f"{principal.id}@gateway")
        return Engine(store, self.root, principal, SeatPolicy(store), host="gateway")

    def category(self, task: Record, name: str = "Animation") -> Record:
        return next(c for c in self.engine.children(task.id, "category") if c.body["name"] == name)


def _publish(engine: Engine, category: Record, name: str, tmp: Path, inputs=()) -> Record:
    work = engine.create_work(category.id, name, "blender")
    scene = tmp / f"{name}.blend"
    scene.write_text(name)
    wv = engine.new_work_version(work.id, UploadedFile(scene, stamps=tuple(inputs)))

    def extract(directory: Path):
        (directory / f"{name}.abc").write_text(f"{name} cache")
        return [("cache", directory / f"{name}.abc")]

    return engine.publish(wv.id, extract, "cache")


@pytest.fixture
def studio(tmp_path) -> Studio:
    root = tmp_path / "show"
    root.mkdir()
    store = FileStore(root / ".tik", "arda@studio")
    engine = Engine(store, root, ARDA, host="studio")
    project = engine.create_project("Show")
    assets = engine.create_subproject(project.id, "Assets", "asset")
    hero = engine.create_task(assets.id, "hero", ["Rig"])
    shots = engine.create_subproject(project.id, "Shots", "shot")
    sh010 = engine.create_subproject(shots.id, "SH010", "shot")
    anim = engine.create_task(sh010.id, "anim", ["Animation"])
    lighting = engine.create_task(sh010.id, "lighting", ["Lighting"])
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    rig_category = engine.children(hero.id, "category")[0]
    rig_pv = _publish(engine, rig_category, "rig", scratch)
    light_category = engine.children(lighting.id, "category")[0]
    other_pv = _publish(engine, light_category, "light", scratch)
    # The studio's animator used the rig in the shot: the shot depends on it.
    anim_category = engine.children(anim.id, "category")[0]
    _publish(engine, anim_category, "blocking", scratch, inputs=[rig_pv.id])
    seat = engine.create_principal(project.id, "Jane Doe", "external", "jane@example.com")
    assignment = engine.create_assignment(anim.id, seat.id)
    return Studio(root, engine, project, sh010, anim, lighting, rig_pv, other_pv, seat, assignment)


PLUGINS = """
from pathlib import Path

from tik_manager5.plugins.api import Extractor, ValidationResult, Validator


class SceneNotEmpty(Validator):
    name = "scene_not_empty"
    dcc = "blender"
    target = "scene"

    def check(self, context):
        scene = context.dcc.get_scene_file() if context.dcc else None
        if not scene or not Path(scene).read_text():
            return ValidationResult.failed("The scene is empty.")
        return ValidationResult.ok()


class Cache(Extractor):
    name = "cache"
    dcc = "blender"
    role = "cache"

    def extract(self, output_dir, context):
        raise RuntimeError("never run on a studio machine for a submission")


class NoBadWords(Validator):
    name = "no_bad_words"
    dcc = "blender"
    target = "package"

    def check(self, context):
        for element in context.elements:
            if "BAD" in Path(element.path).read_text():
                return ValidationResult.failed(f"{element.role} says BAD.")
        return ValidationResult.ok()
"""


@pytest.fixture
def plugin_dir(tmp_path) -> Path:
    folder = tmp_path / "plugins"
    folder.mkdir()
    (folder / "checks.py").write_text(PLUGINS, encoding="utf-8")
    return folder
