"""A small sample TM5 project for the hub's tests and screenshots.

    python sample_project.py build ROOT      # project, work versions, publishes, presence
    python sample_project.py heartbeat ROOT  # other users' DCCs beat once (presence turns live)
    python sample_project.py dcc ROOT WORK_ID  # Adam's DCC: New Version, two publishes
    python sample_project.py conflict ROOT RECORD_ID FIELD ARDA_JSON ADAM_JSON
        # Arda and Adam change one field at the same time, on machines not synced yet
    python sample_project.py workflows ROOT  # publish workflow files, a selection, and a
        # publish version made by the anim workflow (after build)
    python sample_project.py inbox ROOT STATE  # a real gateway: two freelancers invited,
        # three submissions in the studio's inbox, one validated (after build)
    python sample_project.py gateway STATE  # serve that gateway again until stdin closes,
        # after the freelancer pulls (prints {"url": ...} when ready)
    python sample_project.py maya RUNTIME_DIR  # a stand-in Maya serving the hub from inside
        # (tik_bridge.dcc_host; needs bridge/ on PYTHONPATH) until stdin closes; prints
        # {"discovery": ...} when ready

Work versions and publish versions are written in-process, as a DCC does: the
sidecar does not serve scene-writing calls. Thumbnails are small generated PNGs.
"""

from __future__ import annotations

import colorsys
import contextlib
import io
import json
import math
import os
import struct
import sys
import threading
import zlib
from pathlib import Path

from tik_manager5.engine import Engine, Principal
from tik_manager5.plugins import ExtractedElement, Extractor, ValidationResult, Validator

ARDA = Principal("arda", "Arda Kutlu", "user")
ADAM = Principal("adam", "Adam Davis", "user")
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
    layout, layout_versions = work(sh20, "anim", "Layout", "main", "maya", 1, 0.3)

    def extract(directory: Path):
        (directory / "hero.abc").write_bytes(b"alembic" * 2000)
        (directory / "hero_preview.mov").write_bytes(b"mov" * 5000)
        return [
            ExtractedElement("cache", directory / "hero.abc", {"extractor": "alembic"}),
            ExtractedElement("preview", directory / "hero_preview.mov", {"extractor": "playblast"}),
        ]

    geo1 = engine.publish(hero_versions[2].id, extract, "cache", notes="First")
    geo2 = engine.publish(hero_versions[3].id, extract, "cache", notes="Topo")
    engine.promote_publish_version(geo1.id)

    def anim_extract(directory: Path):
        (directory / "anim.abc").write_bytes(b"anim" * 4000)
        return [("cache", directory / "anim.abc")]

    engine.publish(anim_versions[-1].id, anim_extract, "cache", inputs=[geo2.id])

    def layout_extract(directory: Path):
        # A playblast bundle: one image sequence per camera, its pieces named.
        (directory / "layout.ma").write_text("maya layout")
        folder = directory / "layout_preview"
        folder.mkdir()
        pieces = {}
        for camera in ("persp", "shotCam"):
            for frame in (1001, 1002, 1003):
                (folder / f"{camera}.{frame}.jpg").write_bytes(b"jpg")
            pieces[camera] = {
                "path": f"{camera}.1001-1003#.jpg",
                "extension": ".jpg",
                "sequential": True,
            }
        # One mp4 per camera for review (TM5-105).
        review = directory / "layout_review"
        review.mkdir()
        videos = {}
        for camera in ("persp", "shotCam"):
            (review / f"{camera}.mp4").write_bytes(b"mp4" * 300)
            videos[camera] = {"path": f"{camera}.mp4", "extension": ".mp4", "sequential": False}
        return [
            ("source", directory / "layout.ma"),
            ExtractedElement("preview", folder, {"bundle_info": pieces, "extractor": "preview"}),
            ExtractedElement("review", review, {"bundle_info": videos, "extractor": "preview"}),
        ]

    # The layout was blocked with the first model publish and never updated (TM5-30).
    engine.publish(
        layout_versions[0].id,
        layout_extract,
        "source",
        notes="Blocking cameras",
        inputs=[geo1.id],
    )

    # Other artists have works open (presence notes, as their DCCs write them).
    adam = Engine.open(root, ADAM, host="ws-adam")
    adam.open_presence(anim.id, anim_versions[-1].id, dcc="maya")
    mia = Engine.open(root, MIA, host="ws-mia")
    mia.open_presence(light.id, dcc="houdini")
    mia.open_presence(anim.id, anim_versions[-2].id, dcc="maya")

    return {
        "project_id": project.id,
        "anim_work_id": anim.id,
        "anim_work_name": anim.body["name"],
        "anim_category_id": anim.parent_id,
        "anim_task_id": anim_task.id,
        "layout_work_id": layout.id,
        "layout_category_id": layout.parent_id,
        "hero_model_work_id": hero_model.id,
        "hero_model_work_name": hero_model.body["name"],
        "hero_model_category_id": hero_model.parent_id,
        "hero_model_latest": hero_versions[-1].id,
        "hero_model_publish_id": geo1.parent_id,
        "anim_scene": str(root / anim_versions[-1].body["scene_path"]),
        "work_versions_in_anim": len(anim_versions),
    }


def heartbeat(root: Path) -> None:
    """Every note of Adam and Mia is rewritten once: same ``since``, ``beat`` + 1."""
    for principal, host in ((ADAM, "ws-adam"), (MIA, "ws-mia")):
        engine = Engine.open(root, principal, host=host)
        for work in engine.index.records("work"):
            for note in engine.store.read_presence(work.id):
                if note.actor == engine.store.actor:
                    info = {**note.info, "user": note.user, "host": note.host, "pid": note.pid}
                    engine.store.write_presence(work.id, info)


def dcc_session(root: Path, work_id: str) -> dict:
    """What an artist's DCC does with a work the hub made: New Version (a new
    work version derived from the latest), then publish the latest two work versions."""
    engine = Engine.open(root, ADAM, host="ws-adam")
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


def conflict(root: Path, record_id: str, field: str, arda_value, adam_value) -> dict:
    """Arda and Adam change the same field without seeing each other's change (their
    machines had not synced): both values compete and the field is conflicted
    (docs/decisions/0003). Each engine reads the project first, then writes blind."""
    arda = Engine.open(root, ARDA, host="ws-arda")
    adam = Engine.open(root, ADAM, host="ws-adam")
    for engine in (arda, adam):
        engine.index.refresh = lambda: None  # a sync lag: neither sees the other's write
    a = arda.annotate(record_id, field, arda_value)
    b = adam.annotate(record_id, field, adam_value)
    return {"arda": a.id, "adam": b.id, "shown": max(a.id, b.id)}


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
    from tik_manager5.plugins import PluginRegistry
    from tik_manager5.workflows import Workflow, WorkflowRunner, library_for, parse_workflow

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


# External seats and the studio's inbox (docs/decisions/0007) --------------------------------
# A real gateway (gateway/run_gateway.py's server, in this process) serves the project; two
# freelancers are invited, join, save work versions and submit publishes through HTTP, as
# `tik seat` does. The studio's plugins (STATE/plugins) are what the hub's Validate runs.

INBOX_PLUGINS = """
from pathlib import Path

from tik_manager5.plugins.api import Extractor, ValidationResult, Validator


class SceneSaved(Validator):
    name = "scene_saved"
    dcc = "maya"
    target = "scene"

    def check(self, context):
        scene = context.dcc.get_scene_file() if context.dcc else None
        if not scene or not Path(scene).is_file() or not Path(scene).read_text().strip():
            return ValidationResult.failed("The Maya scene is empty.")
        return ValidationResult.ok()


class Alembic(Extractor):
    name = "alembic"
    dcc = "maya"
    role = "cache"

    def extract(self, output_dir, context):
        raise RuntimeError("never run on a studio machine for a submission")


class FrameRange(Validator):
    name = "frame_range"
    dcc = "maya"
    target = "package"

    def check(self, context):
        for element in context.elements:
            if element.role != "cache":
                continue
            first = Path(element.path).read_text().splitlines()[0]
            end = int(first.rsplit("-", 1)[-1])
            if end != 1096:
                return ValidationResult.failed(
                    f"The cache stops at frame {end}; the shot ends at 1096."
                )
        return ValidationResult.ok()
"""


def _gateway_modules():
    """``tik_gateway`` from the checkout this engine comes from (``<repo>/gateway``)."""
    import tik_manager5

    gateway = Path(tik_manager5.__file__).resolve().parents[2] / "gateway"
    if str(gateway) not in sys.path:
        sys.path.insert(0, str(gateway))
    from tik_gateway.cli import main as gateway_main
    from tik_gateway.server import make_server

    return gateway_main, make_server


def _quiet(call, *argv) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = call([str(a) for a in argv])
    if code != 0:
        raise RuntimeError(f"{argv[0]} failed ({code}): {out.getvalue()}")
    return out.getvalue()


def _serve(make_server, db: Path, port: int = 0):
    server = make_server(db, "127.0.0.1", port)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    return server, thread


def _stop(server, thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(5)
    server.db.close()


def inbox(root: Path, state: Path) -> dict:
    """Jane Doe (SH0010/anim) and Bob Freelance (SH0020/anim) join through a real gateway and
    submit: Jane's first take (validated by the studio here), Bob's take whose cache stops
    short of the shot (fails Validate) and Jane's second take (held). Jane's sandbox is
    pulled, so the hub can open it as her."""
    from tik_manager5.cli import main as tik_main
    from tik_manager5.inbox import validate
    from tik_manager5.seats import GatewayClient, SeatProfiles, decode_invitation

    gateway_main, make_server = _gateway_modules()
    state.mkdir(parents=True, exist_ok=True)
    os.environ["TIK_SEATS_CONFIG"] = str(state / "seats.json")
    os.environ["TIK_USER"] = ARDA.id
    plugins = state / "plugins"
    plugins.mkdir(exist_ok=True)
    (plugins / "studio_checks.py").write_text(INBOX_PLUGINS, encoding="utf-8")
    db = state / "gateway.sqlite3"
    server, thread = _serve(make_server, db)
    try:
        url = server.url
        _quiet(gateway_main, "add-project", root, "--db", db, "--url", url)

        def invite(name: str, task: str) -> tuple[str, str]:
            out = _quiet(gateway_main, "invite", root, "--db", db, "--name", name, "--task", task)
            seat_id = out.split()[1]
            invitation = next(x for x in out.splitlines() if x.startswith("tik-invite:"))
            return seat_id, invitation

        jane_id, jane_invite = invite("Jane Doe", "Sequences/SEQ010/SH0010/anim")
        bob_id, bob_invite = invite("Bob Freelance", "Sequences/SEQ010/SH0020/anim")
        sandbox = state / "jane-sandbox"
        _quiet(tik_main, "seat", "join", jane_invite, "--sandbox", sandbox)
        profile = SeatProfiles().get()
        jane = GatewayClient(profile.url, refresh_token=profile.refresh_token)
        bob = GatewayClient(url)
        bob.join(decode_invitation(bob_invite)[1])

        studio = Engine.open(root, ARDA, host="ws-arda")

        def animation(shot: str) -> str:
            for task in studio.index.records("task"):
                parent = studio.index.find(task.parent_id or "")
                if task.body["name"] == "anim" and parent and studio.label(parent.id) == shot:
                    return next(
                        c.id
                        for c in studio.children(task.id, "category")
                        if c.body["name"] == "Animation"
                    )
            raise LookupError(shot)

        files = state / "files"
        files.mkdir(exist_ok=True)

        def take(client, category_id, work, notes, end, *, work_id=None):
            if work_id is None:
                work_id = client.create_work(category_id, work, "maya")["id"]
            scene = files / f"{work}_{end}.ma"
            scene.write_text(f"maya scene by {work}: frames 1001-{end}\n")
            wv = client.save_work_version(work_id, scene, notes=notes, dcc_version="2025")
            cache = files / f"{work}_{end}.abc"
            cache.write_text(f"frames 1001-{end}\n" + "alembic " * 400)
            preview = files / f"{work}_{end}_preview.mov"
            preview.write_bytes(b"mov" * 2500)
            answer = client.submit(
                wv["id"], [("cache", cache), ("preview", preview)], "cache", notes=notes
            )
            return work_id, wv, answer["submission"]["id"]

        jane_work, _, first = take(
            jane, animation("SH0010"), "jane", "Blocking pass, ready for review", 1096
        )
        _, _, bob_take = take(bob, animation("SH0020"), "bob", "First pass on SH0020", 1090)
        _, _, second = take(
            jane, None, "jane", "Polish pass with new arcs", 1096, work_id=jane_work
        )
        studio.refresh()
        validate(studio, first, plugin_dirs=[plugins], entry_points=False)
        _quiet(tik_main, "seat", "pull")
    finally:
        _stop(server, thread)
    return {
        "gateway_url": url,
        "plugins": str(plugins),
        "seats_config": str(state / "seats.json"),
        "sandbox": str(sandbox),
        "jane_id": jane_id,
        "bob_id": bob_id,
        "validated": first,
        "failing": bob_take,
        "held": second,
        "sh10_anim_task_id": studio.index.get(animation("SH0010")).parent_id,
    }


def gateway(state: Path) -> None:
    """Serve STATE's gateway again on the address the seat joined, let Jane pull (her
    sandbox catches up with the studio's decisions), say so and serve until stdin closes."""
    from urllib.parse import urlsplit

    from tik_manager5.cli import main as tik_main
    from tik_manager5.seats import SeatProfiles

    _gateway_main, make_server = _gateway_modules()
    os.environ["TIK_SEATS_CONFIG"] = str(state / "seats.json")
    profile = SeatProfiles().get()
    server, thread = _serve(make_server, state / "gateway.sqlite3", urlsplit(profile.url).port)
    try:
        _quiet(tik_main, "seat", "pull")
        print(json.dumps({"url": server.url}), flush=True)
        sys.stdin.read()
    finally:
        _stop(server, thread)


def maya(runtime_dir: Path) -> None:
    """A stand-in Maya with the sidecar inside it, as the shelf's Tik Manager button starts it.

    Its scene is a text file; thumbnails are generated PNGs; Import and Reference record
    what they were given (``maya.log`` beside the discovery file)."""
    from tik_bridge.dcc_host import DccHost
    from tik_bridge.handlers.base import DccHandler

    log = runtime_dir / "maya.log"
    edited = runtime_dir / "edited"  # a test writes it: the artist changed the scene

    class FakeMaya(DccHandler):
        name = "maya"
        formats = [".ma", ".mb"]
        thumbnails_enabled = True

        def __init__(self):
            self.scene: str | None = None
            self.modified = False
            self.hue = 0.6
            self.stamps: dict[str, tuple[str, int]] = {}
            self.notes: dict[str, dict] = {}
            self.fps = 24.0
            self.ranges = (1.0, 1.0, 100.0, 100.0)

        def get_dcc_version(self) -> str:
            return "2025"

        def get_fps(self):
            return self.fps

        def set_fps(self, fps) -> None:
            self.fps = float(fps)

        def get_ranges(self):
            from tik_bridge.handlers.base import FrameRanges

            return FrameRanges(*self.ranges)

        def set_ranges(self, ranges) -> None:
            self.ranges = tuple(float(v) for v in ranges)

        def _save_as(self, abs_path: str) -> str:
            Path(abs_path).write_text("maya scene\n")
            self.scene, self.modified = abs_path, False
            edited.unlink(missing_ok=True)
            return abs_path

        def _save(self, abs_path: str) -> None:
            Path(abs_path).write_text("maya scene (saved)\n")
            self.modified = False

        def selection_count(self) -> int:
            return 2  # a lamp and a chair are always selected

        def _save_selection(self, abs_path: str) -> str:
            Path(abs_path).write_text("maya scene: lamp, chair\n")
            return abs_path

        def _capture_thumbnail(self, abs_path: str, width: int, height: int) -> bool:
            write_png(Path(abs_path), width, height, self.hue)
            self.hue = (self.hue + 0.05) % 1.0
            return True

        def open(self, abs_path, force: bool = True) -> None:
            if self.modified and not force:
                raise RuntimeError("The scene has unsaved changes.")
            self.scene, self.modified = str(abs_path), False

        def is_modified(self) -> bool:
            return self.modified or edited.exists()

        def current_scene(self) -> str | None:
            return self.scene

        def import_scene(self, abs_path: str):
            with open(log, "a", encoding="utf-8") as handle:
                handle.write(f"import {abs_path}\n")
            return []

        def reference_scene(self, abs_path: str, namespace: str = "") -> str:
            with open(log, "a", encoding="utf-8") as handle:
                handle.write(f"reference {abs_path}\n")
            return "ref"

        def iter_input_stamps(self):
            for node, (publish_version_id, number) in self.stamps.items():
                yield publish_version_id, number, node

        def write_input_stamp(self, node, publish_version_id: str, number: int) -> None:
            self.stamps[str(node)] = (publish_version_id, int(number))

        def write_ingest_info(self, node, info) -> None:
            self.notes[str(node)] = dict(info)

        def ingest_info(self, node) -> dict:
            return dict(self.notes.get(str(node), {}))

        def select_nodes(self, nodes) -> None:
            with open(log, "a", encoding="utf-8") as handle:
                handle.write(f"select {' '.join(map(str, nodes))}\n")

        def remove_input(self, node) -> None:
            self.stamps.pop(str(node), None)
            self.notes.pop(str(node), None)
            with open(log, "a", encoding="utf-8") as handle:
                handle.write(f"remove {node}\n")

        def reload_input(self, node) -> bool:
            with open(log, "a", encoding="utf-8") as handle:
                handle.write(f"reload {node}\n")
            return True

    # The Animation category's publish (TM4's: forbidden_nodes and turtle, then source,
    # alembic and preview) as stand-in plugins, loaded the way TIK_PLUGIN_PATH loads them.
    plugins = runtime_dir / "plugins" / "maya"
    plugins.mkdir(parents=True, exist_ok=True)
    (plugins / "standin_publish.py").write_text(
        MAYA_PUBLISH_PLUGINS.replace("@RUNTIME@", str(runtime_dir).replace("\\", "/")),
        encoding="utf-8",
    )
    os.environ["TIK_PLUGIN_PATH"] = str(runtime_dir / "plugins")
    host = DccHost(
        FakeMaya(), runtime_dir=str(runtime_dir), principal=ARDA, window_handle=4242
    ).start()
    print(json.dumps({"discovery": host.discovery, "runtime_dir": str(runtime_dir)}), flush=True)
    try:
        while sys.stdin.read(4096):
            pass
    finally:
        host.stop()


MAYA_PUBLISH_PLUGINS = '''
from pathlib import Path

from tik_manager5.plugins import Extractor, Ingestor, Setting, ValidationResult, Validator

RUNTIME = Path("@RUNTIME@")


class ForbiddenNodes(Validator):
    """Forbidden Nodes: node types a publish must not carry."""

    name = "forbidden_nodes"
    label = "Forbidden Nodes"
    dcc = "maya"

    def check(self, context):
        if (RUNTIME / "cleaned").exists():
            return ValidationResult.ok("No forbidden nodes.")
        return ValidationResult.failed(
            "2 forbidden nodes (unknown).", items=["|mystery1", "|mystery2"]
        )

    def fix(self, context, result):
        (RUNTIME / "cleaned").write_text("yes")
        if context.dcc is not None:  # deleting nodes leaves the scene modified, as in Maya
            context.dcc.modified = True
        return self.check(context)

    def select(self, context, result):
        (RUNTIME / "selected").write_text(" ".join(result.items))


class Turtle(Validator):
    """Turtle Nodes: no Turtle render nodes."""

    name = "turtle"
    label = "Turtle Nodes"
    dcc = "maya"

    def check(self, context):
        found = ["|TurtleRenderOptions"]
        return ValidationResult.failed("1 Turtle node in the scene.", items=found)

    def select(self, context, result):
        (RUNTIME / "selected").write_text(" ".join(result.items))


class Source(Extractor):
    """Source Scene: the scene file itself."""

    name = "source"
    label = "Source Scene"
    dcc = "maya"
    extensions = (".ma",)

    def extract(self, output_dir, context):
        path = Path(output_dir) / (context.name + ".ma")
        path.write_text(Path(context.dcc.get_scene_file()).read_text())
        return [self.element(path)]


class Alembic(Extractor):
    """Alembic: the scene's geometry as an Alembic cache."""

    name = "alembic"
    label = "Alembic"
    dcc = "maya"
    extensions = (".abc",)
    # As the real one: the frame range follows the start_frame / end_frame metadata.
    settings = {
        "Animation": {
            "start_frame": Setting(
                None, type="float", label="Start Frame", from_metadata="start_frame"
            ),
            "end_frame": Setting(None, type="float", label="End Frame", from_metadata="end_frame"),
            "sub_steps": Setting(1, type="int", label="Sub Steps"),
        }
    }

    def extract(self, output_dir, context):
        steps = context.settings.get("Animation", {}).get("sub_steps", 1)
        path = Path(output_dir) / (context.name + ".abc")
        path.write_text("alembic, %s sub steps" % steps)
        return [self.element(path)]


class Preview(Extractor):
    """Multi Preview: a playblast of every camera."""

    name = "preview"
    label = "Multi Preview"
    dcc = "maya"
    optional = True
    extensions = (".jpg",)
    settings = {
        "cameras": Setting([], type="list"),
        "start_frame": Setting(None, type="float"),
        "end_frame": Setting(None, type="float"),
        "resolution": Setting([1920, 1080], type="vector2Int"),
    }

    def default_settings(self):
        values = super().default_settings()
        values["cameras"] = ["|shotCam", "|witnessCam"]
        return values

    def extract(self, output_dir, context):
        path = Path(output_dir) / (context.name + ".jpg")
        path.write_bytes(b"jpg")
        elements = [self.element(path)]
        if context.settings.get("start_frame") is not None:  # Create Preview (TM5-152)
            movie = Path(output_dir) / (context.name + "_review.mp4")
            movie.write_text(repr(sorted(context.settings.items())))
            elements.append(self.element(movie, role="review", preview=True))
        return elements


class IngestAlembic(Ingestor):
    """Ingest Alembic: a cache comes in as the publishing category wants it."""

    name = "alembic"
    label = "Ingest Alembic"
    dcc = "maya"
    extensions = (".abc",)
    modes = ("import", "reference")

    def ingest(self, request, context):
        with open(RUNTIME / "maya.log", "a", encoding="utf-8") as handle:
            handle.write("%s %s %s\\n" % (request.mode, context.category, request.path))
        context.dcc.write_input_stamp(request.path.stem, request.publish_version_id, request.number)
        return self.stamp(request)


class ImagePlane(Ingestor):
    """Image Plane: an image or image sequence on the camera."""

    name = "image_plane"
    label = "Image Plane"
    dcc = "maya"
    extensions = (".jpg", ".png", ".exr")

    def ingest(self, request, context):
        with open(RUNTIME / "maya.log", "a", encoding="utf-8") as handle:
            handle.write("image_plane %s %s\\n" % (request.sequential, request.path.name))
        context.dcc.write_input_stamp(
            "plane_" + request.path.name.split(".")[0], request.publish_version_id, request.number
        )
        return self.stamp(request)


class ImportAnything(Ingestor):
    """Import Anything: brings any file in as it is."""

    name = "anything"
    label = "Import Anything"
    dcc = "maya"

    def ingest(self, request, context):
        with open(RUNTIME / "maya.log", "a", encoding="utf-8") as handle:
            handle.write("anything %s %s\\n" % (request.mode, request.path))
        context.dcc.write_input_stamp(request.path.stem, request.publish_version_id, request.number)
        return self.stamp(request)
'''


def main(argv: list[str]) -> int:
    commands = {
        "build": 2,
        "heartbeat": 2,
        "dcc": 3,
        "conflict": 6,
        "workflows": 2,
        "inbox": 3,
        "gateway": 2,
        "maya": 2,
    }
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
    elif argv[0] == "inbox":
        print(json.dumps(inbox(root, Path(argv[2]).resolve())))
    elif argv[0] == "gateway":
        gateway(root)
    elif argv[0] == "maya":
        maya(root)
    elif argv[0] == "conflict":
        values = (json.loads(argv[4]), json.loads(argv[5]))
        print(json.dumps(conflict(root, argv[2], argv[3], *values)))
    else:
        heartbeat(root)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
