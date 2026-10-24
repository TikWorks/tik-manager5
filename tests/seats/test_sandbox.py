"""A seat's sandbox: the mirror skips records it has, and a pull re-reads only the local
copies whose stat changed since they were last hashed."""

from __future__ import annotations

import hashlib
import os
import time

import pytest

from tik_manager5.core.records import Record
from tik_manager5.seats import sandbox as sandbox_module
from tik_manager5.seats.errors import SeatUnreachable
from tik_manager5.seats.sandbox import Sandbox
from tik_manager5.store.fs import FileStore


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def age(path, seconds: int = 60) -> None:
    """Move a file's mtime back, past the window in which its stat cannot be trusted."""
    old = time.time_ns() - seconds * 1_000_000_000
    os.utime(path, ns=(old, old))


class FakeClient:
    """A gateway whose view holds fixed files; ``download`` writes their bytes (aged, as
    GatewayClient dates checked bytes, unless ``fresh``, so the sandbox may trust their
    stat)."""

    def __init__(self, files: dict[str, bytes]):
        self.files = dict(files)
        self.downloads: list[str] = []
        self.fresh = False

    def view(self):
        return {
            "records": [],
            "files": [
                {"record_id": p, "role": "main", "path": p, "sha256": sha(b), "size": len(b)}
                for p, b in self.files.items()
            ],
        }

    def download(self, record_id, role, target):
        self.downloads.append(record_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.files[record_id])
        if not self.fresh:
            age(target)
        return target


@pytest.fixture
def counted(monkeypatch):
    hashed: list[str] = []
    real = sandbox_module._sha256

    def counting(path):
        hashed.append(path.name)
        return real(path)

    monkeypatch.setattr(sandbox_module, "_sha256", counting)
    return hashed


def test_a_pull_after_a_download_reads_nothing(tmp_path, counted):
    box = Sandbox(tmp_path / "box", "seat1")
    client = FakeClient({"a/rig.abc": b"rig", "b/tex.png": b"texture"})
    first = box.pull(client)
    assert sorted(first.downloaded) == ["a/rig.abc", "b/tex.png"]
    client.downloads.clear()
    second = box.pull(client)  # download() checked the bytes: remembered as they arrived
    assert second.unchanged == 2 and not client.downloads
    assert counted == []  # nothing re-read


def test_a_copy_hashed_once_is_not_read_again(tmp_path, counted):
    box = Sandbox(tmp_path / "box", "seat1")
    client = FakeClient({"a/rig.abc": b"rig"})
    box.pull(client)
    box.pulled_path.unlink()
    assert box.pull(client).unchanged == 1 and counted == ["rig.abc"]
    counted.clear()
    assert box.pull(client).unchanged == 1 and counted == []


def test_a_just_modified_copy_is_rehashed_until_it_settles(tmp_path, counted):
    # On disks with whole-second (or coarser) mtimes a same-size edit in the same tick
    # leaves the stat unchanged, so a copy modified just now is never remembered.
    box = Sandbox(tmp_path / "box", "seat1")
    client = FakeClient({"a/rig.abc": b"rig"})
    client.fresh = True
    box.pull(client)
    target = box.root / "a" / "rig.abc"
    assert box.pull(client).unchanged == 1 and counted == ["rig.abc"]
    assert box.pull(client).unchanged == 1 and counted == ["rig.abc"] * 2
    target.write_bytes(b"RIG")  # same size, same tick: caught because it was re-read
    assert box.pull(client).downloaded == ["a/rig.abc"]
    age(target)
    counted.clear()
    box.pull(client)
    box.pull(client)
    assert counted == ["rig.abc"]


def test_a_copy_of_another_size_is_fetched_without_hashing(tmp_path, counted):
    box = Sandbox(tmp_path / "box", "seat1")
    client = FakeClient({"a/rig.abc": b"rig"})
    box.pull(client)
    (box.root / "a" / "rig.abc").write_bytes(b"edited locally")
    counted.clear()
    result = box.pull(client)
    assert result.downloaded == ["a/rig.abc"] and counted == []
    assert (box.root / "a" / "rig.abc").read_bytes() == b"rig"


def test_a_same_size_local_edit_is_noticed(tmp_path):
    box = Sandbox(tmp_path / "box", "seat1")
    client = FakeClient({"a/rig.abc": b"rig"})
    box.pull(client)
    box.pull(client)  # remembered now
    target = box.root / "a" / "rig.abc"
    stat = target.stat()
    target.write_bytes(b"RIG")
    os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    result = box.pull(client)
    assert result.downloaded == ["a/rig.abc"]
    assert target.read_bytes() == b"rig"


def test_a_new_upstream_hash_is_fetched_even_when_remembered(tmp_path):
    box = Sandbox(tmp_path / "box", "seat1")
    client = FakeClient({"a/rig.abc": b"rig"})
    box.pull(client)
    box.pull(client)
    client.files["a/rig.abc"] = b"RIG"  # same size, a newer publish
    result = box.pull(client)
    assert result.downloaded == ["a/rig.abc"]
    assert (box.root / "a" / "rig.abc").read_bytes() == b"RIG"


def test_a_damaged_cache_only_costs_a_rehash(tmp_path, counted):
    box = Sandbox(tmp_path / "box", "seat1")
    client = FakeClient({"a/rig.abc": b"rig"})
    box.pull(client)
    box.pull(client)
    box.pulled_path.write_text("{not json", encoding="utf-8")
    counted.clear()
    result = box.pull(client)
    assert result.unchanged == 1 and counted == ["rig.abc"]


def test_an_interrupted_pull_keeps_what_it_knew_of_the_files_it_did_not_reach(
    tmp_path, counted, monkeypatch
):
    box = Sandbox(tmp_path / "box", "seat1")
    client = FakeClient({"a/one.abc": b"one", "b/two.abc": b"two", "c/three.abc": b"three"})
    box.pull(client)
    client.files["b/two.abc"] = b"TWO"  # must download, and the link drops
    real_download = client.download

    def drop(record_id, role, target):
        raise SeatUnreachable("the home connection dropped")

    monkeypatch.setattr(client, "download", drop)
    with pytest.raises(SeatUnreachable):
        box.pull(client)
    monkeypatch.setattr(client, "download", real_download)
    counted.clear()
    result = box.pull(client)
    assert result.downloaded == ["b/two.abc"] and result.unchanged == 2
    assert counted == []  # b's stamp was still known, so neither b nor c was read


def test_an_interrupted_pull_drops_paths_gone_from_the_view(tmp_path, monkeypatch):
    box = Sandbox(tmp_path / "box", "seat1")
    client = FakeClient({"a/one.abc": b"one", "b/two.abc": b"two", "c/three.abc": b"three"})
    box.pull(client)
    del client.files["c/three.abc"]
    client.files["a/one.abc"] = b"ONE"

    def drop(record_id, role, target):
        raise SeatUnreachable("the home connection dropped")

    monkeypatch.setattr(client, "download", drop)
    with pytest.raises(SeatUnreachable):
        box.pull(client)
    assert sorted(box._load_pulled()) == ["a/one.abc", "b/two.abc"]  # c left the view


def test_mirror_skips_records_already_there(tmp_path, monkeypatch):
    box = Sandbox(tmp_path / "box", "seat1")
    records = [Record.new("project", None, "u1", {"name": f"p{i}"}).to_dict() for i in range(3)]
    assert box.mirror(records) == 3

    def refuse(self, record):
        raise AssertionError("an already-mirrored record was written again")

    monkeypatch.setattr(FileStore, "put_record", refuse)
    assert box.mirror(records) == 0
    monkeypatch.undo()
    extra = Record.new("project", None, "u1", {"name": "p3"}).to_dict()
    assert box.mirror([*records, extra]) == 1
    assert box.store().record_path(extra["id"]).is_file()
