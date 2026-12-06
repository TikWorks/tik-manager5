"""Studio identity (TM5-121): a permanent random uid, made only on purpose, read without writing."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest

from tik_manager5.core.errors import PermissionDenied
from tik_manager5.core.ids import is_id
from tik_manager5.core.records import Record
from tik_manager5.engine.errors import StudioNotFound
from tik_manager5.engine.settings import (
    STUDIO_IDENTITY_ID,
    STUDIO_RECORD_ID,
    Studio,
    UserSettings,
    resolve,
    short_uid,
)
from tik_manager5.store.fs import store as store_mod

from .conftest import ADAM, ARDA


def snapshot(folder: Path) -> dict[str, tuple[int, int]]:
    return {
        str(p.relative_to(folder)): (p.stat().st_size, p.stat().st_mtime_ns)
        for p in sorted(folder.rglob("*"))
    }


def test_init_writes_a_random_uid_and_a_name(tmp_path):
    studio = Studio.init(tmp_path, "Studio X", ARDA)
    record = studio.record()
    assert record.body["name"] == "Studio X" and is_id(record.body["uid"])
    assert studio.uid == record.body["uid"] and studio.name == "Studio X"
    other = Studio.init(tmp_path / "..", "Other", ARDA)  # another folder, another studio
    assert other.uid != studio.uid
    assert short_uid(studio.uid) == studio.uid.replace("-", "")[-6:]


def test_racing_inits_agree_on_one_uid(tmp_path):
    barrier = threading.Barrier(6)
    uids, errors = [], []

    def init(i):
        studio = Studio(tmp_path, ARDA if i % 2 else ADAM, host=f"ws{i}", max_age=0)
        barrier.wait()
        try:
            studio.create(f"Studio {i}")
            uids.append(studio.uid)
        except Exception as exc:  # noqa: BLE001 - reported below
            errors.append(exc)

    threads = [threading.Thread(target=init, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert len(set(uids)) == 1 and len(uids) == 6


def test_a_mistyped_folder_creates_nothing(tmp_path):
    missing = tmp_path / "studoi"
    with pytest.raises(StudioNotFound, match="not exist|cannot be reached"):
        Studio(missing, ARDA).set("preview", "codec", "h264")
    assert not missing.exists()
    with pytest.raises(StudioNotFound, match="does not exist"):
        Studio.init(missing, "Studio X", ARDA)
    assert not missing.exists()
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(StudioNotFound, match="not a studio yet"):
        Studio(empty, ARDA).set("preview", "codec", "h264")
    assert list(empty.iterdir()) == []
    assert Studio(empty, ARDA).status()["exists"] is False


def test_a_store_without_its_record_is_damaged_not_a_new_studio(tmp_path):
    (tmp_path / ".tik-studio" / "events" / "someone@ws").mkdir(parents=True)
    with pytest.raises(StudioNotFound, match="damaged") as caught:
        Studio.init(tmp_path, "Studio X", ARDA)
    assert caught.value.damaged
    assert Studio(tmp_path, ARDA).status()["damaged"] is True


def test_an_old_studio_gets_its_uid_once(tmp_path):
    old = Studio(tmp_path, ARDA, max_age=0)
    engine = old.engine()
    engine.ctx.write(Record.new("studio", None, "arda", {"name": "Old"}, id=STUDIO_RECORD_ID))
    assert old.uid is None and old.name == "Old"
    first, second = Studio(tmp_path, ARDA, host="a"), Studio(tmp_path, ADAM, host="b")
    first.set("preview", "codec", "h264")
    second.set("preview", "crf_value", 20)
    assert first.uid == second.uid and is_id(first.uid)
    assert old.engine().index.get(STUDIO_IDENTITY_ID).body["uid"] == first.uid
    # init on an existing studio keeps it: same uid, same name
    assert Studio.init(tmp_path, "New name", ARDA).uid == first.uid
    assert Studio(tmp_path, ARDA).name == "Old"


def test_rename_keeps_the_uid(tmp_path):
    studio = Studio.init(tmp_path, "Studio X", ARDA)
    uid = studio.uid
    studio.rename("Studio Ex")
    assert (studio.name, studio.uid) == ("Studio Ex", uid)


def test_reading_a_studio_never_writes(tmp_path, monkeypatch):
    studio_dir = tmp_path / "studio"
    studio_dir.mkdir()
    made = Studio.init(studio_dir, "Studio X", ARDA)
    made.set("preview", "codec", "h264")
    made.set("categories", "Groom", {"type": "asset"})
    # Any record read from its file would make a scan write the folder's pack (TM5-25).
    monkeypatch.setattr(store_mod, "_PACK_AFTER", 1)
    (studio_dir / "templates").mkdir()
    (studio_dir / "plugins").mkdir()
    before = snapshot(studio_dir)
    os.chmod(studio_dir / ".tik-studio", 0o555)
    try:
        UserSettings.load().set("general", "studio_folder", str(studio_dir))
        reader = Studio(studio_dir, ADAM, host="ci")
        resolved = resolve(studio=reader)
        assert resolved.get("preview", "codec") == "h264"
        assert "Groom" in resolved.categories()
        status = reader.status()
        assert status["exists"] and status["name"] == "Studio X"
        from tik_manager5.engine.templates import studio_templates_dirs
        from tik_manager5.plugins.folders import default_plugin_folders, load_plugin_folders
        from tik_manager5.plugins.registry import PluginRegistry

        assert studio_dir / "templates" in studio_templates_dirs()
        load_plugin_folders(PluginRegistry(), default_plugin_folders(), "maya")
    finally:
        os.chmod(studio_dir / ".tik-studio", 0o755)
    assert snapshot(studio_dir) == before


def test_a_read_only_studio_folder_refuses_with_a_sentence(tmp_path, monkeypatch):
    studio = Studio.init(tmp_path, "Studio X", ARDA)

    def refuse(record):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(studio.engine().ctx, "write", refuse)
    with pytest.raises(PermissionDenied, match="cannot write the studio folder"):
        studio.set("preview", "codec", "h264")


def test_settings_report_where_the_studio_is(tmp_path):
    studio = Studio.init(tmp_path, "Studio X", ARDA)
    where = resolve(studio=studio).where["studio"]
    assert where == {
        "folder": str(tmp_path),
        "uid": studio.uid,
        "short_uid": short_uid(studio.uid),
        "name": "Studio X",
        "exists": True,
        "reachable": True,
        "writable": True,
        "damaged": False,
    }
    offline = resolve(studio=Studio(tmp_path / "gone", ARDA)).where["studio"]
    assert (offline["reachable"], offline["exists"], offline["writable"]) == (False, False, False)


def test_a_studio_record_from_a_newer_tm5_is_not_mistaken_for_no_studio(tmp_path):
    from tik_manager5.core.errors import SchemaTooNew

    studio = Studio.init(tmp_path, "Studio X", ARDA, mode="open")
    path = studio.engine().store.record_path(STUDIO_RECORD_ID)
    data = json.loads(path.read_text())
    data["schema_version"] = 99  # only a newer TM5 reads it
    os.chmod(path, 0o644)
    path.write_text(json.dumps(data))
    fresh = Studio(tmp_path, ARDA, max_age=0)
    # "upgrade TM5", not "not a studio yet" / "damaged": nothing to re-create here
    with pytest.raises(SchemaTooNew):
        fresh.accept("01a0db4d-0000-7000-8000-000000000001", "Show", {})
    with pytest.raises(SchemaTooNew):
        fresh.create("Studio X")
