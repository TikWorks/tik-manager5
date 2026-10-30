"""Rotating JSON-lines log files per kind of process (TM5-162)."""

from __future__ import annotations

import json
import logging
import os
import sys
import time

from tik_manager5.support import logs


def _lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_setup_writes_json_lines_with_session_and_context(tmp_path):
    path = logs.setup("hub", "info", directory=tmp_path)
    assert path == tmp_path / "hub.jsonl"
    log = logging.getLogger("tik_manager5_hub.thing")
    log.info("opened %s", "demo", extra={"context": {"project": "p1"}})
    log.debug("not written at info")
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        logging.getLogger("tik_manager5").exception("failed")
    rows = _lines(path)
    assert rows[0]["message"].startswith("hub started") and rows[0]["context"]["engine"]
    opened = next(r for r in rows if r["message"] == "opened demo")
    assert opened["process"] == "hub" and opened["session"] == logs.SESSION_ID
    assert opened["context"] == {"project": "p1"} and opened["time"].endswith("Z")
    assert not any(r["message"] == "not written at info" for r in rows)
    failed = next(r for r in rows if r["message"] == "failed")
    assert failed["level"] == "ERROR" and "RuntimeError: boom" in failed["exception"]
    assert logs.current_log_file() == path


def test_level_changes_and_root_logger_is_left_alone(tmp_path):
    path = logs.setup("maya", "warning", directory=tmp_path)
    logging.getLogger("tik_bridge.x").info("quiet")
    logging.getLogger("some_dcc").warning("not ours")
    logs.set_level("debug")
    logging.getLogger("tik_bridge.x").debug("loud")
    messages = [r["message"] for r in _lines(path)]
    assert "quiet" not in messages and "not ours" not in messages and "loud" in messages
    assert logs.current_level() == "debug"


def test_one_file_per_process_kind_and_rotation(tmp_path):
    logs.setup("sidecar", "info", directory=tmp_path, max_bytes=2000, backups=2)
    for i in range(80):
        logging.getLogger("tik_manager5").info("line %d %s", i, "x" * 40)
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["sidecar.jsonl", "sidecar.jsonl.1", "sidecar.jsonl.2"]
    logs.setup("houdini", "info", directory=tmp_path)
    assert (tmp_path / "houdini.jsonl").exists()
    assert logs.log_file("Max 2025!", tmp_path).name == "max_2025_.jsonl"


def test_tail_and_unwritable_folder(tmp_path):
    path = tmp_path / "hub.jsonl"
    path.write_text("".join(f"line {i}\n" for i in range(100)))
    assert logs.tail(path, 3) == ["line 97", "line 98", "line 99"]
    assert logs.tail(tmp_path / "missing.jsonl") == [] and logs.tail(None) == []
    blocker = tmp_path / "file"
    blocker.write_text("")
    assert logs.setup("hub", directory=blocker / "logs") is None


def test_log_dir_follows_the_cache_or_its_own_variable(tmp_path, monkeypatch):
    monkeypatch.delenv("TIK_LOG_DIR")
    monkeypatch.setenv("TIK_CACHE_DIR", str(tmp_path / "Tik" / "cache"))
    assert logs.log_dir() == tmp_path / "Tik" / "logs"
    monkeypatch.setenv("TIK_LOG_DIR", str(tmp_path / "elsewhere"))
    assert logs.log_dir() == tmp_path / "elsewhere"


def test_user_level_comes_from_the_settings(tmp_path):
    from tik_manager5.engine.settings import UserSettings

    assert logs.user_level() == "info"
    UserSettings.load().set("general", "log_level", "debug")
    assert logs.user_level() == "debug"


def test_crash_handler_logs_then_calls_the_previous_hook(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(sys, "excepthook", lambda *a: seen.append(a[0]))
    path = logs.setup("hub", directory=tmp_path)
    logs.install_excepthook("hub")
    logs.install_excepthook("hub")  # once is enough
    try:
        raise ValueError("uncaught")
    except ValueError:
        sys.excepthook(*sys.exc_info())
    assert seen == [ValueError]
    crash = [r for r in _lines(path) if r["level"] == "CRITICAL"]
    assert len(crash) == 1 and "ValueError: uncaught" in crash[0]["exception"]


def test_a_rotation_another_process_blocks_waits_and_loses_nothing(tmp_path, monkeypatch):
    """A second Maya holds maya.jsonl open; on Windows the rename is refused. Lines keep
    going to the file (no '--- Logging error ---' per line) and rotation comes back later."""
    path = logs.setup("maya", "info", directory=tmp_path, max_bytes=500, backups=2)
    handler = logs._STATE["handler"]
    errors = []
    monkeypatch.setattr(handler, "handleError", errors.append)
    real_rename, real_replace = os.rename, os.replace

    def in_use(real):
        def move(source, dest):
            if os.fspath(source) == str(path):
                raise PermissionError(13, "in use by another process")
            return real(source, dest)

        return move

    monkeypatch.setattr(os, "rename", in_use(real_rename))
    monkeypatch.setattr(os, "replace", in_use(real_replace))
    for i in range(50):
        logging.getLogger("tik_manager5").info("line %d %s", i, "x" * 40)
    assert errors == []
    messages = [r["message"] for r in _lines(path)]
    assert all(f"line {i} {'x' * 40}" in messages for i in range(50))
    assert sorted(p.name for p in tmp_path.iterdir()) == ["maya.jsonl"]  # nothing lost
    monkeypatch.setattr(os, "rename", real_rename)
    monkeypatch.setattr(os, "replace", real_replace)
    handler._retry_at = 0.0  # the minute has passed
    logging.getLogger("tik_manager5").info("after")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["maya.jsonl", "maya.jsonl.1"]
    assert [r["message"] for r in _lines(path)] == ["after"]


def test_a_refused_shift_keeps_the_moved_file_for_the_next_rotation(tmp_path, monkeypatch):
    """The current file was moved aside, then shifting maya.jsonl.1 is refused (a
    diagnostics bundle has it open). The moved lines wait in '.rotating' and the next
    rotation finishes it instead of overwriting them."""
    logs.setup("maya", "info", directory=tmp_path, max_bytes=500, backups=3)
    handler = logs._STATE["handler"]
    errors = []
    monkeypatch.setattr(handler, "handleError", errors.append)
    log = logging.getLogger("tik_manager5")
    for i in range(10):
        log.info("before %d", i)
    assert (tmp_path / "maya.jsonl.1").exists()
    real_replace = os.replace

    def held(source, dest):
        if os.fspath(source).endswith(".jsonl.1"):
            raise PermissionError(13, "in use by another process")
        return real_replace(source, dest)

    monkeypatch.setattr(os, "replace", held)
    for i in range(5):
        log.info("held %d", i)
    assert errors == []
    rotating = tmp_path / "maya.jsonl.rotating"
    assert rotating.exists() and handler._retry_at > 0
    monkeypatch.setattr(os, "replace", real_replace)
    handler._retry_at = 0.0  # the minute has passed
    for i in range(20):
        log.info("after %d", i)
        if not rotating.exists():
            break
    assert not rotating.exists() and errors == []
    messages = [r["message"] for p in tmp_path.glob("maya.jsonl*") for r in _lines(p)]
    assert all(f"held {i}" in messages for i in range(5))


def test_another_process_rotating_right_now_is_left_alone(tmp_path):
    """A fresh '.rotating' this process did not leave is another process in the middle
    of its rotation: shifting the old files too would delete one early and leave no .1."""
    logs.setup("maya", "info", directory=tmp_path, max_bytes=500, backups=3)
    handler = logs._STATE["handler"]
    (tmp_path / "maya.jsonl.1").write_text("one\n", encoding="utf-8")
    (tmp_path / "maya.jsonl.2").write_text("two\n", encoding="utf-8")
    (tmp_path / "maya.jsonl.rotating").write_text("theirs\n", encoding="utf-8")
    handler.doRollover()
    assert (tmp_path / "maya.jsonl.rotating").read_text(encoding="utf-8") == "theirs\n"
    assert (tmp_path / "maya.jsonl.1").read_text(encoding="utf-8") == "one\n"
    assert (tmp_path / "maya.jsonl.2").read_text(encoding="utf-8") == "two\n"
    assert not (tmp_path / "maya.jsonl.3").exists()


def test_an_abandoned_rotating_file_is_finished(tmp_path):
    """A '.rotating' older than ROTATE_RETRY was left by a process that crashed: its lines
    become .1 rather than wait forever."""
    logs.setup("maya", "info", directory=tmp_path, max_bytes=500, backups=3)
    handler = logs._STATE["handler"]
    (tmp_path / "maya.jsonl.1").write_text("one\n", encoding="utf-8")
    rotating = tmp_path / "maya.jsonl.rotating"
    rotating.write_text("theirs\n", encoding="utf-8")
    old = time.time() - logs.ROTATE_RETRY - 5
    os.utime(rotating, (old, old))
    handler.doRollover()
    assert not rotating.exists()
    assert (tmp_path / "maya.jsonl.1").read_text(encoding="utf-8") == "theirs\n"
    assert (tmp_path / "maya.jsonl.2").read_text(encoding="utf-8") == "one\n"
