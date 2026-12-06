"""A big project for measuring the hub: hundreds of work versions, real-sized thumbnails.

    python hub/tools/stress_project.py ROOT [--versions 500] [--works 30] [--publishes 60]
                                            [--machines 20]

ROOT gets one asset with a work ``model_Model_heavy`` of ``--versions`` work versions (and
``--publishes`` publish versions), plus ``--works`` ordinary works of 3 to 12 versions each
spread over assets and shots, so the tree and the works lists are busy too. The ordinary
works are saved from ``--machines`` workstations, each with its own event log, as on a
show where people work on many machines: every refresh reads every log. Thumbnails are
480x270 PNGs (a DCC's playblast frame is about that size), cycled from a few pre-rendered
ones so building stays fast. Prints the ids the benchmark needs as JSON.

Point ROOT at a slow share (a NAS drive) to see the hub as a studio does.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
for path in (REPO / "src", REPO / "hub" / "pytests"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from sample_project import ADAM, ARDA, write_png  # noqa: E402

from tik_manager5.engine import Engine  # noqa: E402

THUMB_W, THUMB_H = 480, 270
NOTES = [
    "Blocked in the primary forms",
    "Refined silhouette, fixed the collar",
    "UVs laid out, ready for rig review",
    "Topology pass after rig feedback",
    "Final cleanup",
    "Client notes: larger lantern",
    "",
]


class StressHandler:
    """Writes a small text scene and copies one of a few pre-rendered thumbnails."""

    def __init__(self, dcc: str, thumbs: list[bytes]):
        self.name = dcc
        self.formats = [{"maya": ".ma", "houdini": ".hip", "nuke": ".nk"}.get(dcc, ".ma")]
        self.thumbs = thumbs
        self.n = 0

    def save_as(self, abs_path: str) -> str:
        Path(abs_path).write_text(f"{self.name} scene\n")
        return abs_path

    def save(self, abs_path: str | None = None) -> None:
        if abs_path:
            Path(abs_path).write_text(f"{self.name} scene (saved)\n")

    def version(self) -> str:
        return "2027"

    def thumbnail(self, abs_path: str, width: int, height: int) -> str | None:
        Path(abs_path).parent.mkdir(parents=True, exist_ok=True)
        Path(abs_path).write_bytes(self.thumbs[self.n % len(self.thumbs)])
        self.n += 1
        return abs_path

    def read_input_stamps(self) -> list[str]:
        return []


def _thumbs(cache: Path) -> list[bytes]:
    out = []
    for i in range(6):
        path = cache / f"thumb{i}.png"
        if not path.exists():
            write_png(path, THUMB_W, THUMB_H, i / 6)
        out.append(path.read_bytes())
    return out


def build(root: Path, versions: int, works: int, publishes: int, machines: int = 20) -> dict:
    started = time.time()
    root.mkdir(parents=True, exist_ok=True)
    thumbs = _thumbs(HERE / ".thumbs")
    engine = Engine.open(root, ARDA, host="ws-arda")
    project = engine.create_project("Stress Show")
    assets = engine.create_subproject(project.id, "Assets", "asset")
    shots = engine.create_subproject(project.id, "Shots", "shot")
    heavy_asset = engine.create_subproject(assets.id, "Heavy", "character")
    task = engine.create_task(heavy_asset.id, "model", ["Model", "Rig"])
    model = next(c for c in engine.children(task.id, "category") if c.body["name"] == "Model")
    heavy = engine.create_work(model.id, "heavy", "maya")
    handler = StressHandler("maya", thumbs)
    made = []
    for i in range(versions):
        made.append(engine.new_work_version(heavy.id, handler, NOTES[i % len(NOTES)]))
        if (i + 1) % 100 == 0:
            print(f"  {i + 1} work versions", file=sys.stderr)

    def extract(directory: Path):
        (directory / "heavy.abc").write_bytes(b"alembic" * 200)
        return [("cache", directory / "heavy.abc")]

    step = max(1, versions // max(1, publishes))
    for i in range(0, min(versions, publishes * step), step):
        engine.publish(made[i].id, extract, "cache", notes=f"Publish of v{i + 1:03d}")

    # Ordinary works, so the tree and the works lists look like a show's.
    categories = []
    for n in range(max(1, works // 3)):
        parent = engine.create_subproject(
            (assets if n % 2 else shots).id, f"{'ast' if n % 2 else 'sh'}{n:03d}", "asset"
        )
        t = engine.create_task(parent.id, "main", ["Model", "Animation", "Lighting"])
        categories += engine.children(t.id, "category")
    hosts = [engine] + [
        Engine.open(root, ARDA, host=f"ws-{k:02d}") for k in range(1, max(1, machines))
    ]
    for n in range(works):
        category = categories[n % len(categories)]
        saver = hosts[n % len(hosts)]
        w = saver.create_work(category.id, f"w{n:03d}", "maya")
        h = StressHandler("maya", thumbs)
        for i in range(3 + n % 10):
            saver.new_work_version(w.id, h, NOTES[i % len(NOTES)])

    # Someone else has the heavy work open.
    adam = Engine.open(root, ADAM, host="ws-adam")
    adam.open_presence(heavy.id, made[-1].id, dcc="maya")
    return {
        "root": str(root),
        "heavy_work_id": heavy.id,
        "heavy_category_id": model.id,
        "heavy_versions": versions,
        "seconds": round(time.time() - started, 1),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("root")
    parser.add_argument("--versions", type=int, default=500)
    parser.add_argument("--works", type=int, default=30)
    parser.add_argument("--publishes", type=int, default=60)
    parser.add_argument("--machines", type=int, default=20)
    args = parser.parse_args(argv)
    if os.path.exists(os.path.join(args.root, ".tik")):
        parser.error(f"{args.root} is already a project")
    built = build(Path(args.root), args.versions, args.works, args.publishes, args.machines)
    print(json.dumps(built))
    return 0


if __name__ == "__main__":
    sys.exit(main())
