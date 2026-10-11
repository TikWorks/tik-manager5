"""End to end: two machines on a sync folder (Dropbox), each with its own copy of the project.

``sync`` plays the sync tool: it copies what one side has and the other lacks, and when
both sides created the same claim file it keeps one and renames the other to a
"conflicted copy", as Dropbox does. Between syncs each machine only sees its own copy,
so its exclusive create of ``v00001.claim`` succeeds even if the other machine made one too.

Without a relay that produces two v001 work versions. Through one relay it never does.
"""

from __future__ import annotations

import filecmp
import os
import shutil
from pathlib import Path

from tik_manager5.engine import Engine, Numbering, Principal
from tik_manager5.relay.local import LocalRelaySettings
from tik_manager5.store.fs.conflicts import parse_claim_filename

from ..integration.scenario import FakeSceneHandler

ARDA = Principal("arda", "Arda")
ANIL = Principal("anil", "Anil")


def _files(root: Path) -> set[Path]:
    out = set()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") or d == ".tik"]
        for name in filenames:
            if not name.startswith("."):  # temp and lock files never sync
                out.add((Path(dirpath) / name).relative_to(root))
    return out


def sync(a: Path, b: Path) -> list[Path]:
    """Make both folders hold the same files, the way a sync tool does. Returns the
    conflicted copies it made."""
    conflicts = []
    files_a, files_b = _files(a), _files(b)
    for rel in sorted(files_a | files_b):
        src_a, src_b = a / rel, b / rel
        if rel in files_a and rel not in files_b:
            src_b.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_a, src_b)
        elif rel in files_b and rel not in files_a:
            src_a.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_b, src_a)
        elif not filecmp.cmp(src_a, src_b, shallow=False):
            parsed = parse_claim_filename(rel.name)
            if parsed is not None and not parsed.conflicted:
                # Two machines created the same claim: keep A's, rename B's.
                copy = rel.with_name(f"{rel.stem} (Anil's conflicted copy){rel.suffix}")
                shutil.copy2(src_b, a / copy)
                shutil.copy2(src_b, b / copy)
                shutil.copy2(src_a, src_b)
                conflicts.append(copy)
            else:
                # Pointers, scene files: the sync tool keeps one (A's here).
                shutil.copy2(src_a, src_b)
    return conflicts


class Machine:
    def __init__(self, root: Path, principal: Principal, host: str, settings_path: Path):
        self.root = root
        self.settings = LocalRelaySettings(settings_path, env={})
        self.principal, self.host = principal, host

    def engine(self) -> Engine:
        # A fresh engine each time, like opening the DCC panel again after the sync.
        return Engine.open(
            self.root, self.principal, host=self.host, numbering=Numbering(self.settings)
        )


def _two_machines(tmp_path: Path):
    arda = Machine(tmp_path / "arda-dropbox" / "Demo", ARDA, "ws-arda", tmp_path / "arda.json")
    anil = Machine(tmp_path / "anil-dropbox" / "Demo", ANIL, "ws-anil", tmp_path / "anil.json")
    engine = arda.engine()
    project = engine.create_project("Demo")
    task = engine.create_task(project.id, "anim", ["Animation"])
    (category,) = engine.children(task.id, "category")
    work = engine.create_work(category.id, "main", "maya")
    anil.root.mkdir(parents=True)
    sync(arda.root, anil.root)
    return arda, anil, project, work


def _save_round(arda: Machine, anil: Machine, work_id: str) -> list[int]:
    """Both machines save a new work version before the sync tool runs, then it syncs."""
    numbers = [
        machine.engine().new_work_version(work_id, FakeSceneHandler(content=machine.host))
        for machine in (arda, anil)
    ]
    sync(arda.root, anil.root)
    return [r.body["number"] for r in numbers]


def _work_version_numbers(machine: Machine, work_id: str) -> list[int]:
    engine = machine.engine()
    engine.refresh()
    return sorted(r.body["number"] for r in engine.index.children(work_id, "work_version"))


def test_without_a_relay_two_machines_save_the_same_number(tmp_path):
    arda, anil, _project, work = _two_machines(tmp_path)
    assert _save_round(arda, anil, work.id) == [1, 1]
    # The duplicate is real: two v001 records, and a conflicted claim copy on disk.
    assert _work_version_numbers(arda, work.id) == [1, 1]
    claims = arda.engine().store.list_claims(work.id)
    assert [(c.number, c.conflicted) for c in claims] == [(1, False), (1, True)]


def test_through_one_relay_two_machines_never_share_a_number(tmp_path, relay):
    arda, anil, project, work = _two_machines(tmp_path)
    secret = relay.server.db.add_project(project.id, "Demo")
    # Arda points the project at the relay; the annotation reaches Anil through the sync.
    arda.settings.set_secret(project.id, secret)
    arda.engine().set_relay(project.id, relay.url)
    sync(arda.root, anil.root)
    anil.settings.set_secret(project.id, secret)

    rounds = 3
    seen: list[int] = []
    for _ in range(rounds):
        seen += _save_round(arda, anil, work.id)
    assert sorted(seen) == list(range(1, 2 * rounds + 1))
    for machine in (arda, anil):
        assert _work_version_numbers(machine, work.id) == list(range(1, 2 * rounds + 1))
        claims = machine.engine().store.list_claims(work.id)
        assert not [c for c in claims if c.conflicted]
        assert {c.extra.get("relay") for c in claims} == {"issued"}
    # Each scene file exists once, under its own number.
    scenes = sorted(
        p.name
        for p in (arda.root / "anim" / "Animation" / "maya" / "anim_Animation_main").iterdir()
    )
    assert scenes == [f"anim_Animation_main_v{n:03d}.ma" for n in range(1, 2 * rounds + 1)]
