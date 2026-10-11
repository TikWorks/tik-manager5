"""A small real project on disk: FileStore under ``<root>/.tik``, real scene and publish files.

Shared by the integration tests and the CLI tests.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tik_manager5.engine import Engine, Principal

ARDA = Principal("arda", "Arda")
ANIL = Principal("anil", "Anil")


@dataclass
class FakeSceneHandler:
    """Writes a real file where a DCC would write a scene."""

    name: str = "maya"
    dcc_version: str = "2025"
    formats: list[str] = field(default_factory=lambda: [".ma", ".mb"])
    content: str = "scene"
    stamps: list[str] = field(default_factory=list)
    fail: bool = False

    def save_as(self, abs_path: str) -> str:
        if self.fail:
            raise RuntimeError("Maya crashed")
        Path(abs_path).write_text(f"{self.content}\n{abs_path}\n")
        return abs_path

    def version(self) -> str:
        return self.dcc_version

    def save(self, abs_path: str | None = None) -> None:
        Path(abs_path).write_text(f"{self.content} (saved)\n")

    def thumbnail(self, abs_path: str, width: int, height: int) -> str | None:
        Path(abs_path).write_bytes(b"\xff\xd8jpg")
        return abs_path

    def read_input_stamps(self) -> list[str]:
        return list(self.stamps)


def extractor(files: dict[str, tuple[str, bytes]]):
    """An extractor writing ``{role: (name, content)}`` into the package directory."""

    def run(directory: Path):
        out = []
        for role, (name, content) in files.items():
            path = directory / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            out.append((role, path))
        return out

    return run


def open_engine(root: Path, principal: Principal = ARDA, cache: Path | None = None) -> Engine:
    return Engine.open(root, principal, host="ws1", cache_path=cache)


def build(root: Path, cache: Path | None = None, work_versions: int = 4) -> dict[str, Any]:
    """Create a project with a model publish version consumed by an animation work version.

    Returns the ids of interest under readable keys.
    """
    eng = open_engine(root, ARDA, cache)
    project = eng.create_project("Demo")
    assets = eng.create_subproject(project.id, "assets", "asset")
    chair = eng.create_subproject(assets.id, "chair", "asset")
    model = eng.create_task(chair.id, "model", ["Model"])
    (model_category,) = eng.children(model.id, "category")
    model_work = eng.create_work(model_category.id, "main", "maya")
    seq = eng.create_subproject(project.id, "SEQ01", "sequence")
    shot = eng.create_subproject(seq.id, "SH010", "shot")
    anim = eng.create_task(shot.id, "anim", ["Animation"])
    (anim_category,) = eng.children(anim.id, "category")
    anim_work = eng.create_work(anim_category.id, "main", "maya")

    handler = FakeSceneHandler(content="model")
    model_work_versions = [
        eng.new_work_version(model_work.id, handler) for _ in range(work_versions)
    ]
    geo1 = eng.publish(
        model_work_versions[-1].id,
        extractor({"geo": ("chair.abc", b"abc v1"), "preview": ("thumbs/chair.jpg", b"jpg")}),
        "geo",
        notes="first",
    )
    consumer = eng.new_work_version(
        anim_work.id, FakeSceneHandler(content="anim", stamps=[geo1.id])
    )
    # A save that crashed leaves an abandoned claim once a later work version exists.
    try:
        eng.new_work_version(anim_work.id, FakeSceneHandler(fail=True))
    except RuntimeError:
        pass
    anim_v3 = eng.new_work_version(anim_work.id, FakeSceneHandler(content="anim"))
    model_next = eng.new_work_version(model_work.id, handler)
    geo2 = eng.publish(model_next.id, extractor({"geo": ("chair.abc", b"abc v2")}), "geo")
    eng.promote_publish_version(geo1.id)

    eng.annotate(shot.id, "label", "Shot 10")
    eng.annotate(shot.id, "status", "wip")
    anil = open_engine(root, ANIL)
    anil.annotate(shot.id, "status", "approved")  # saw arda's "wip": the latest change wins
    anil.annotate(chair.id, "label", "Chair (anil)")
    eng.annotate(model_work_versions[0].id, "deleted", True)
    close(eng)
    close(anil)
    return {
        "project": project.id,
        "assets": assets.id,
        "chair": chair.id,
        "model": model.id,
        "model_category": model_category.id,
        "model_work": model_work.id,
        "seq": seq.id,
        "shot": shot.id,
        "anim": anim.id,
        "anim_category": anim_category.id,
        "anim_work": anim_work.id,
        "model_v1": model_work_versions[0].id,
        "model_latest": model_next.id,
        "geo1": geo1.id,
        "geo2": geo2.id,
        "publish": geo1.parent_id,
        "consumer": consumer.id,
        "anim_v3": anim_v3.id,
    }


def close(engine: Engine) -> None:
    cache = getattr(engine.index, "cache", None)
    if cache is not None:
        cache.close()


def answers(eng: Engine, ids: dict[str, str]) -> dict[str, Any]:
    """Every question the hub would ask, for comparing two engines or two cache builds."""
    eng.refresh()
    out: dict[str, Any] = {}
    for name, rid in sorted(ids.items()):
        out[name] = (
            eng.label(rid),
            eng.status(rid),
            eng.is_deleted(rid),
            [r.id for r in eng.children(rid)],
            [r.id for r in eng.children(rid, include_deleted=True)],
            [r.id for r in eng.index.latest_per_actor(rid, "status")],
        )
    work, anim_work, publish = ids["model_work"], ids["anim_work"], ids["publish"]
    out["work_versions"] = [v.id for v in eng.index.work_versions(work)]
    out["work_versions_all"] = [
        v.body["number"] for v in eng.index.work_versions(work, include_deleted=True)
    ]
    out["latest"] = eng.latest_work_version(work).id
    out["latest_anim"] = eng.latest_work_version(anim_work).id
    out["publish_of"] = eng.publish_of(work).id
    out["resolve"] = eng.resolve(publish).id
    out["resolve_pinned"] = eng.resolve(publish, 1).id
    out["resolve_promoted"] = eng.resolve(publish, via="promoted").id
    out["publish_versions"] = [p.id for p in eng.index.publish_versions(publish)]
    out["out_of_date"] = [(o.input.id, o.current.id) for o in eng.out_of_date(ids["consumer"])]
    out["consumers"] = [r.id for r in eng.consumers_of(ids["geo1"])]
    out["inputs"] = [r.id for r in eng.inputs_of(ids["consumer"])]
    out["frozen"] = [p.id for p in eng.index.publish_versions_of_work_version(ids["model_latest"])]
    out["verify"] = [
        eng.verify_publish_version(ids["geo1"]),
        eng.verify_publish_version(ids["geo2"]),
    ]
    out["abandoned"] = [(c.stream_id, c.number) for c in eng.abandoned_claims()]
    return out
