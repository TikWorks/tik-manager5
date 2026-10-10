"""A small sample TM5 project for the hub's tests and screenshots.

    python sample_project.py build ROOT      # project, work versions, publishes, presence
    python sample_project.py heartbeat ROOT  # other users' DCCs beat once (presence turns live)
    python sample_project.py dcc ROOT WORK_ID  # Anil's DCC: Increment Version, two publishes
    python sample_project.py conflict ROOT RECORD_ID FIELD ARDA_JSON ANIL_JSON
        # Arda and Anil change one field at the same time, on machines not synced yet
    python sample_project.py workflows ROOT  # publish workflow files, a selection, and a
        # publish version made by the anim workflow (after build)

Work versions and publish versions are written in-process, as the DCC panel does: the
sidecar does not serve scene-writing calls. Thumbnails are small generated PNGs.
"""

from __future__ import annotations

import colorsys
import json
import math
import struct
import sys
import zlib
from pathlib import Path

from tik.engine import Engine, Principal
from tik.plugins import Extractor, ValidationResult, Validator

ARDA = Principal("arda", "Arda Kutlu", "user")
ANIL = Principal("anil", "Anil Demir", "user")
MIA = Principal("mia", "Mia Chen", "user")


def write_png(path: Path, width: int, height: int, hue: float) -> None:
    """A soft two-tone gradient with a lit sphere, so thumbnails look like renders."""
    rows = []
    cx, cy, radius = width * 0.62, height * 0.55, height * 0.34
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            t = (x / width + y / height) / 2
            r, g, b = colorsys.hsv_to_rgb((hue + 0.08 * t) % 1.0, 0.45, 0.28 + 0.35 * (1 - t))
            d = math.hypot(x - cx, y - cy)
            if d < radius:
                shade = max(
                    0.0,
                    1 - math.hypot(x - cx + radius * 0.35, y - cy + radius * 0.35) / (radius * 1.6),
                )
                r, g, b = colorsys.hsv_to_rgb((hue + 0.5) % 1.0, 0.25, 0.35 + 0.6 * shade)
            row += bytes(int(max(0, min(1, c)) * 255) for c in (r, g, b))
        rows.append(bytes(row))

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return (
            struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
    png += chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)


class Handler:
    """Stands in for a DCC: writes a text scene and a PNG thumbnail."""

    def __init__(self, name: str, formats: list[str], dcc_version: str, hue: float):
        self.name = name
        self.formats = formats
        self.dcc_version = dcc_version
        self.hue = hue

    def save_as(self, abs_path: str) -> str:
        Path(abs_path).write_text(f"{self.name} scene\n")
        return abs_path

    def save(self, abs_path: str | None = None) -> None:
        if abs_path:
            Path(abs_path).write_text(f"{self.name} scene (saved)\n")

    def version(self) -> str:
        return self.dcc_version

    def thumbnail(self, abs_path: str, width: int, height: int) -> str | None:
        write_png(Path(abs_path), width, height, self.hue)
        self.hue = (self.hue + 0.04) % 1.0
        return abs_path

    def read_input_stamps(self) -> list[str]:
        return []


DCCS = {
    "maya": ([".ma"], "2025"),
    "houdini": ([".hip"], "20.5"),
    "nuke": ([".nk"], "15.1"),
    "blender": ([".blend"], "4.2"),
}


def handler(dcc: str, hue: float) -> Handler:
    formats, version = DCCS[dcc]
    return Handler(dcc, formats, version, hue)


def build(root: Path) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    engine = Engine.open(root, ARDA, host="ws-arda")
    project = engine.create_project("Demo Show")
    assets = engine.create_subproject(project.id, "Assets", "asset")
    hero = engine.create_subproject(assets.id, "Hero", "character")
    prop = engine.create_subproject(assets.id, "Lantern", "prop")
    seqs = engine.create_subproject(project.id, "Sequences", "sequence")
    seq = engine.create_subproject(seqs.id, "SEQ010", "sequence")
    sh10 = engine.create_subproject(seq.id, "SH0010", "shot")
    sh20 = engine.create_subproject(seq.id, "SH0020", "shot")

    notes = [
        "Blocked in the primary forms",
        "Refined silhouette, fixed the collar",
        "UVs laid out, ready for rig review",
        "Topology pass after rig feedback",
        "Final cleanup",
        "Client notes: larger lantern",
    ]
    categories: dict[str, str] = {}

    def task(parent, name, category_names):
        t = engine.create_task(parent.id, name, category_names)
        for c in engine.children(t.id, "category"):
            categories[f"{parent.id}/{name}/{c.body['name']}"] = c.id
        return t

    task(hero, "model", ["Model", "LookDev"])
    task(hero, "rig", ["Rig"])
    task(prop, "model", ["Model"])
    anim_task = task(sh10, "anim", ["Layout", "Animation"])
    task(sh10, "light", ["Lighting"])
    task(sh10, "comp", ["Comp"])
    task(sh20, "anim", ["Layout", "Animation"])

    def work(parent, task_name, category, work_name, dcc, count, hue):
        category_id = categories[f"{parent.id}/{task_name}/{category}"]
        w = engine.create_work(category_id, work_name, dcc)
        h = handler(dcc, hue)
        work_versions = [
            engine.new_work_version(w.id, h, notes[i % len(notes)]) for i in range(count)
        ]
        return w, work_versions

    hero_model, hero_versions = work(hero, "model", "Model", "main", "maya", 4, 0.58)
    work(hero, "model", "Model", "sculpt", "blender", 2, 0.72)
    work(hero, "rig", "Rig", "main", "maya", 3, 0.62)
    work(prop, "model", "Model", "main", "maya", 2, 0.1)
    anim, anim_versions = work(sh10, "anim", "Animation", "main", "maya", 6, 0.03)
    work(sh10, "anim", "Animation", "blocking", "maya", 2, 0.95)
    light, _ = work(sh10, "light", "Lighting", "main", "houdini", 2, 0.66)
    work(sh10, "comp", "Comp", "main", "nuke", 3, 0.5)
    work(sh20, "anim", "Layout", "main", "maya", 1, 0.3)

    def extract(directory: Path):
        (directory / "hero.abc").write_bytes(b"alembic" * 2000)
        (directory / "hero_preview.mov").write_bytes(b"mov" * 5000)
        return [("cache", directory / "hero.abc"), ("preview", directory / "hero_preview.mov")]

    geo1 = engine.publish(hero_versions[2].id, extract, "cache", notes="First")
    geo2 = engine.publish(hero_versions[3].id, extract, "cache", notes="Topo")
    engine.promote_publish_version(geo1.id)

    def anim_extract(directory: Path):
        (directory / "anim.abc").write_bytes(b"anim" * 4000)
        return [("cache", directory / "anim.abc")]

    engine.publish(anim_versions[-1].id, anim_extract, "cache", inputs=[geo2.id])

    # Other artists have works open (presence notes, as their DCC panels write them).
    anil = Engine.open(root, ANIL, host="ws-anil")
    anil.open_presence(anim.id, anim_versions[-1].id, dcc="maya")
    mia = Engine.open(root, MIA, host="ws-mia")
    mia.open_presence(light.id, dcc="houdini")
    mia.open_presence(anim.id, anim_versions[-2].id, dcc="maya")

    return {
        "project_id": project.id,
        "anim_work_id": anim.id,
        "anim_work_name": anim.body["name"],
        "anim_category_id": anim.parent_id,
        "anim_task_id": anim_task.id,
        "hero_model_work_id": hero_model.id,
        "hero_model_work_name": hero_model.body["name"],
        "hero_model_category_id": hero_model.parent_id,
        "hero_model_latest": hero_versions[-1].id,
        "hero_model_publish_id": geo1.parent_id,
        "anim_scene": str(root / anim_versions[-1].body["scene_path"]),
        "work_versions_in_anim": len(anim_versions),
    }


def heartbeat(root: Path) -> None:
    """Every note of Anil and Mia is rewritten once: same ``since``, ``beat`` + 1."""
    for principal, host in ((ANIL, "ws-anil"), (MIA, "ws-mia")):
        engine = Engine.open(root, principal, host=host)
        for work in engine.index.records("work"):
            for note in engine.store.read_presence(work.id):
                if note.actor == engine.store.actor:
                    info = {**note.info, "user": note.user, "host": note.host, "pid": note.pid}
                    engine.store.write_presence(work.id, info)


def dcc_session(root: Path, work_id: str) -> dict:
    """What an artist's DCC panel does with a work the hub made: Increment Version (a new
    work version derived from the latest), then publish the latest two work versions."""
    engine = Engine.open(root, ANIL, host="ws-anil")
    work = engine.get(work_id)
    latest = engine.latest_work_version(work_id)
    h = handler(work.body["dcc"], 0.08)
    increment = engine.new_work_version(
        work_id, h, "Polish pass on the blocking", derived_from=latest.id
    )

    def extract(directory: Path):
        (directory / "anim.abc").write_bytes(b"anim" * 3000)
        (directory / "anim_preview.mov").write_bytes(b"mov" * 4000)
        return [("cache", directory / "anim.abc"), ("preview", directory / "anim_preview.mov")]

    first = engine.publish(latest.id, extract, "cache", notes="Blocking for layout")
    second = engine.publish(increment.id, extract, "cache", notes="Polish for lighting")
    return {
        "work_version_id": increment.id,
        "work_version_number": increment.body["number"],
        "publish_version_ids": [first.id, second.id],
    }


def conflict(root: Path, record_id: str, field: str, arda_value, anil_value) -> dict:
    """Arda and Anil change the same field without seeing each other's change (their
    machines had not synced): both values compete and the field is conflicted
    (docs/decisions/0003). Each engine reads the project first, then writes blind."""
    arda = Engine.open(root, ARDA, host="ws-arda")
    anil = Engine.open(root, ANIL, host="ws-anil")
    for engine in (arda, anil):
        engine.index.refresh = lambda: None  # a sync lag: neither sees the other's write
    a = arda.annotate(record_id, field, arda_value)
    b = anil.annotate(record_id, field, anil_value)
    return {"arda": a.id, "anil": b.id, "shown": max(a.id, b.id)}


# Publish workflows (docs/decisions/0006) ---------------------------------------------------
# Small stand-ins for a studio's Maya plugins, so a real WorkflowRunner run records real
# provenance (each plugin pinned by version and by the SHA-256 of this file).


class Ngons(Validator):
    dcc = "maya"
    version = "2"

    def check(self, context):
        return ValidationResult.ok()


class FrameRange(Validator):
    name = "frame_range"
    version = "1.4"

    def check(self, context):
        return ValidationResult.warning("Playback range ends at 1100, the shot at 1096.")


class Source(Extractor):
    role = "source"
    version = "3"
    uses_publish_version = False

    def extract(self, output_dir, context):
        path = Path(output_dir) / f"{context.name or 'scene'}.ma"
        path.write_text("maya scene\n")
        return [self.element(path)]


class Alembic(Extractor):
    role = "cache"
    version = "2"
    settings = {"sub_steps": 1}

    def extract(self, output_dir, context):
        path = (
            Path(output_dir) / f"{context.name or 'scene'}_v{context.publish_version or 0:03d}.abc"
        )
        path.write_bytes(b"alembic" * 1500)
        return [self.element(path)]


class AbcCheck(Validator):
    name = "abc_check"
    target = "package"
    requires = ("cache",)

    def check(self, context):
        return ValidationResult.ok()


class Turntable(Extractor):
    role = "turntable"

    def extract(self, output_dir, context):
        path = Path(output_dir) / "turntable.mov"
        path.write_bytes(b"mov" * 100)
        return [self.element(path)]


class Playblast(Extractor):
    role = "preview"

    def extract(self, output_dir, context):
        path = Path(output_dir) / f"{context.name or 'scene'}_preview.mov"
        path.write_bytes(b"mov" * 3000)
        return [self.element(path)]


ANIM_WORKFLOW = {
    "schema_version": 1,
    "name": "anim",
    "label": "Animation publish",
    "description": "Shots: checks, the Maya scene, an Alembic cache and a playblast.",
    "version": 3,
    "dcc": "maya",
    "steps": [
        {"id": "ngons", "kind": "validator", "plugin": "ngons"},
        {"id": "frame_range", "plugin": "frame_range"},
        {"id": "source", "kind": "extractor", "plugin": "source"},
        {
            "id": "alembic",
            "kind": "extractor",
            "plugin": "alembic",
            "settings": {"sub_steps": 2},
            "when": {"context": "category", "equals": "Animation"},
        },
        {
            "id": "abc_check",
            "plugin": "abc_check",
            "requires": ["cache"],
            "when": {"context": "category", "equals": "Animation"},
        },
        {
            "id": "turntable",
            "plugin": "turntable",
            "when": {"metadata": "mode", "equals": "turntable"},
        },
        {"id": "playblast", "plugin": "playblast", "after": ["frame_range"]},
    ],
}

# Hand-written, not in the canonical layout `tik workflow format` writes: a warning.
MODEL_WORKFLOW_TEXT = """{
  "schema_version": 1, "name": "model", "label": "Model publish", "version": 2,
  "steps": [
    {"id": "ngons", "plugin": "ngons"},
    {"id": "source", "plugin": "source", "kind": "extractor"},
    {"id": "fbx", "plugin": "fbx", "produces": ["fbx"],
     "when": {"metadata": "export_fbx", "not_equals": false}}
  ]
}
"""

# A step needing a role no earlier step writes: an error, so it cannot be used yet.
LOOKDEV_WORKFLOW = {
    "schema_version": 1,
    "name": "lookdev",
    "label": "Look development",
    "version": 1,
    "steps": [
        {"id": "texture_check", "plugin": "texture_check", "requires": ["textures"]},
        {"id": "source", "kind": "extractor", "plugin": "source"},
    ],
}


def workflows(root: Path) -> dict:
    """Three workflow files (one clean, one with a warning, one with an error), the shot
    SH0010 selecting ``anim``, Hero's model task picking ``model`` for Model, and a second
    publish of SH0010's animation made by running ``anim`` for real."""
    from tik.plugins import PluginRegistry
    from tik.workflows import Workflow, WorkflowRunner, library_for, parse_workflow

    engine = Engine.open(root, ARDA, host="ws-arda")
    library = library_for(engine)
    anim, problems = parse_workflow(ANIM_WORKFLOW)
    assert anim is not None and not problems, problems
    library.write(anim, overwrite=True)
    lookdev, _ = parse_workflow(LOOKDEV_WORKFLOW)
    assert isinstance(lookdev, Workflow)
    library.directory.mkdir(parents=True, exist_ok=True)
    (library.directory / "lookdev.json").write_text(lookdev.dumps(), encoding="utf-8")
    (library.directory / "model.json").write_text(MODEL_WORKFLOW_TEXT, encoding="utf-8")

    def find(kind: str, label: str, parent_id: str | None = None):
        for record in engine.index.records(kind):
            if engine.label(record.id) == label and parent_id in (None, record.parent_id):
                return record
        raise LookupError(f"no {kind} {label}")

    sh10 = find("subproject", "SH0010")
    hero = find("subproject", "Hero")
    hero_model = find("task", "model", hero.id)
    engine.set_metadata(sh10.id, "publish_workflow", "anim")
    engine.set_metadata(hero_model.id, "publish_workflow", {"Model": "model"})

    anim_task = find("task", "anim", sh10.id)
    animation = find("category", "Animation", anim_task.id)
    work = next(
        w for w in engine.children(animation.id, "work") if w.body["name"].endswith("_main")
    )
    latest = engine.latest_work_version(work.id)

    registry = PluginRegistry()
    for plugin in (Ngons, FrameRange, Source, Alembic, AbcCheck, Turntable, Playblast):
        registry.register(plugin)
    runner = WorkflowRunner(registry, "maya")
    (publish,) = engine.children(work.id, "publish")
    number = len(engine.children(publish.id, "publish_version")) + 1
    context = runner.context(
        category="Animation",
        name=work.body["name"],
        metadata={"mode": "anim"},
        publish_version=number,
    )
    provenance: dict = {}

    def extract(directory: Path):
        result = runner.run_workflow(anim, context, output_dir=directory)
        assert result.ok, result.to_dict()
        provenance.update(result.provenance())
        return result.elements

    published = engine.publish(
        latest.id,
        extract,
        "cache",
        notes="Polish pass, made by the anim workflow",
        workflow=provenance,
    )
    return {
        "publish_version_id": published.id,
        "number": published.body["number"],
        "hash": anim.hash,
        "anim_category_id": animation.id,
        "sh10_id": sh10.id,
    }


def main(argv: list[str]) -> int:
    commands = {"build": 2, "heartbeat": 2, "dcc": 3, "conflict": 6, "workflows": 2}
    if not argv or commands.get(argv[0]) != len(argv):
        print(__doc__, file=sys.stderr)
        return 2
    root = Path(argv[1]).resolve()
    if argv[0] == "build":
        print(json.dumps(build(root)))
    elif argv[0] == "dcc":
        print(json.dumps(dcc_session(root, argv[2])))
    elif argv[0] == "workflows":
        print(json.dumps(workflows(root)))
    elif argv[0] == "conflict":
        values = (json.loads(argv[4]), json.loads(argv[5]))
        print(json.dumps(conflict(root, argv[2], argv[3], *values)))
    else:
        heartbeat(root)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
