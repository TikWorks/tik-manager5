import errno
import os

import pytest

from tik_manager5.core.errors import StoreBusy
from tik_manager5.store.fs import atomic


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def flaky(failures, exc_factory):
    calls = {"n": 0}

    def fn():
        calls["n"] += 1
        if calls["n"] <= failures:
            raise exc_factory()
        return "done"

    return fn, calls


def sharing_violation():
    exc = OSError(errno.EACCES, "sharing violation")
    exc.winerror = 32
    return exc


@pytest.mark.parametrize(
    "factory", [lambda: PermissionError(errno.EACCES, "denied"), sharing_violation]
)
def test_retry_busy_recovers(factory):
    clock = FakeClock()
    fn, calls = flaky(3, factory)
    result = atomic.retry_busy(fn, sleep=clock.sleep, clock=clock.clock, rand=lambda: 1.0)
    assert result == "done" and calls["n"] == 4
    # Exponential: 10 ms, 20 ms, 40 ms.
    assert clock.sleeps == pytest.approx([0.01, 0.02, 0.04])


def test_retry_busy_jitter_and_cap():
    clock = FakeClock()
    fn, _ = flaky(10, PermissionError)
    atomic.retry_busy(
        fn, budget=60, base=0.01, cap=0.1, sleep=clock.sleep, clock=clock.clock, rand=lambda: 0.0
    )
    # Full jitter at rand=0 halves every delay; the cap bounds the growth.
    assert clock.sleeps[:4] == pytest.approx([0.005, 0.01, 0.02, 0.04])
    assert max(clock.sleeps) == pytest.approx(0.05)


def test_retry_busy_gives_up_with_store_busy():
    clock = FakeClock()
    fn, _ = flaky(10_000, PermissionError)
    with pytest.raises(StoreBusy) as info:
        atomic.retry_busy(fn, budget=2.0, sleep=clock.sleep, clock=clock.clock)
    assert isinstance(info.value.__cause__, PermissionError)
    assert clock.now <= 2.0


def test_retry_busy_does_not_retry_real_errors():
    fn, calls = flaky(1, lambda: FileNotFoundError("gone"))
    with pytest.raises(FileNotFoundError):
        atomic.retry_busy(fn)
    assert calls["n"] == 1


def test_is_transient():
    assert atomic.is_transient(PermissionError())
    assert atomic.is_transient(sharing_violation())
    assert atomic.is_transient(OSError(errno.EBUSY, "busy"))
    assert not atomic.is_transient(FileNotFoundError())
    assert not atomic.is_transient(OSError(errno.ENOSPC, "full"))
    assert not atomic.is_transient(ValueError())


def test_replace_retries_then_succeeds(tmp_path, monkeypatch):
    src, dst = tmp_path / "new", tmp_path / "dst"
    src.write_bytes(b"new")
    dst.write_bytes(b"old")
    real = atomic._replace_once
    calls = {"n": 0}

    def once(a, b):
        calls["n"] += 1
        if calls["n"] < 3:
            raise sharing_violation()
        real(a, b)

    monkeypatch.setattr(atomic, "_replace_once", once)
    monkeypatch.setattr(atomic.time, "sleep", lambda s: None)
    atomic.replace(src, dst)
    assert dst.read_bytes() == b"new" and not src.exists()
    assert calls["n"] == 3


def test_replace_raises_store_busy(tmp_path, monkeypatch):
    def always(a, b):
        raise PermissionError(errno.EACCES, "held open")

    monkeypatch.setattr(atomic, "_replace_once", always)
    with pytest.raises(StoreBusy):
        atomic.replace(tmp_path / "a", tmp_path / "b", budget=0.05)


def test_publish_exclusive_link(tmp_path):
    target = tmp_path / "rec.json"
    assert atomic.publish_exclusive(target, b"one\n") is True
    with pytest.raises(FileExistsError):
        atomic.publish_exclusive(target, b"two\n")
    assert target.read_bytes() == b"one\n"
    assert os.listdir(tmp_path) == ["rec.json"]


def test_publish_exclusive_falls_back_without_links(tmp_path, monkeypatch):
    def no_links(src, dst):
        raise PermissionError(errno.EPERM, "Operation not permitted")  # FAT, CIFS

    monkeypatch.setattr(atomic.os, "link", no_links)
    target = tmp_path / "rec.json"
    assert atomic.publish_exclusive(target, b"one\n") is False
    assert target.read_bytes() == b"one\n"
    with pytest.raises(FileExistsError):
        atomic.publish_exclusive(target, b"two\n")
    with pytest.raises(FileExistsError):
        atomic.publish_exclusive(target, b"two\n", use_link=False)
    assert os.listdir(tmp_path) == ["rec.json"]


def test_open_shared_read(tmp_path):
    path = tmp_path / "f"
    path.write_bytes(b"abc")
    with atomic.open_shared_read(path) as fh:
        assert fh.read() == b"abc"
        # A swap while a reader holds the file must not fail (Windows relies on
        # FILE_SHARE_DELETE plus POSIX-semantics rename for this).
        tmp = atomic.write_temp(tmp_path, "f", b"xyz")
        atomic.replace(tmp, path)
    assert atomic.read_bytes_shared(path) == b"xyz"
    with pytest.raises(FileNotFoundError):
        atomic.open_shared_read(tmp_path / "missing")


def test_windows_code_is_import_safe():
    # Importing on this platform must not touch ctypes.windll.
    assert atomic.WINDOWS == (os.name == "nt")


def test_lock_waits_through_windows_delete_pending(tmp_path, monkeypatch):
    """Windows says access denied while a released lock file is pending deletion."""
    from tik_manager5.store.fs import lock as lock_mod

    real_open = os.open
    calls = {"n": 0}

    def flaky_open(path, flags, mode=0o777):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise PermissionError(errno.EACCES, "Access is denied", str(path))
        return real_open(path, flags, mode)

    monkeypatch.setattr(lock_mod.os, "name", "nt")
    monkeypatch.setattr(lock_mod.os, "open", flaky_open)
    lock = lock_mod.FileLock(tmp_path / "p.lock", timeout=5.0)
    with lock:
        assert (tmp_path / "p.lock").exists()
    assert calls["n"] == 3


def test_lock_permission_error_is_real_off_windows(tmp_path, monkeypatch):
    from tik_manager5.store.fs import lock as lock_mod

    def denied(path, flags, mode=0o777):
        raise PermissionError(errno.EACCES, "Permission denied", str(path))

    monkeypatch.setattr(lock_mod.os, "name", "posix")
    monkeypatch.setattr(lock_mod.os, "open", denied)
    with pytest.raises(PermissionError):
        lock_mod.FileLock(tmp_path / "p.lock").acquire()


def _acquire_in_thread(lock, seconds):
    """``lock.acquire()`` in a thread: its outcome, or "hung" after ``seconds``."""
    import threading

    outcome = {}

    def run():
        try:
            lock.acquire()
            outcome["result"] = "acquired"
        except StoreBusy as exc:
            outcome["result"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    return outcome.get("result", "hung")


@pytest.mark.parametrize(
    "read_error",
    [PermissionError(errno.EACCES, "Access is denied"), FileNotFoundError(errno.ENOENT, "gone")],
    ids=["unreadable", "vanishing"],
)
def test_lock_times_out_on_a_lock_file_stuck_pending_deletion(tmp_path, monkeypatch, read_error):
    """On an SMB share a lock file can stay pending deletion: creating it is denied and
    reading it fails, for good. The waiter gives up at its timeout instead of spinning."""
    from tik_manager5.store.fs import lock as lock_mod

    def denied(path, flags, mode=0o777):
        raise PermissionError(errno.EACCES, "Access is denied", str(path))

    def unreadable(path):
        raise read_error

    monkeypatch.setattr(lock_mod.os, "name", "nt")
    monkeypatch.setattr(lock_mod.os, "open", denied)
    monkeypatch.setattr(lock_mod.atomic, "read_bytes_shared", unreadable)
    lock = lock_mod.FileLock(tmp_path / "p.lock", stale_after=0.1, timeout=0.5)
    assert isinstance(_acquire_in_thread(lock, 5.0), StoreBusy)


def _rotating_holders(lock_mod, monkeypatch, free_after):
    """The lock changes hands every few ms and is free for us after ``free_after`` s."""
    import itertools
    import time as time_mod

    real_open = os.open
    start = time_mod.monotonic()
    holders = itertools.count()

    def busy_until(path, flags, mode=0o777):
        if time_mod.monotonic() - start < free_after:
            raise FileExistsError(errno.EEXIST, "exists", str(path))
        return real_open(path, flags, mode)

    def next_holder(path):
        return f"holder-{next(holders)}".encode()

    monkeypatch.setattr(lock_mod.os, "open", busy_until)
    monkeypatch.setattr(lock_mod.atomic, "read_bytes_shared", next_holder)


def test_lock_waits_past_its_timeout_while_the_lock_changes_hands(tmp_path, monkeypatch):
    """Under heavy contention (TM5-24, 50 artists on an SMB share) a waiter that sees
    others getting through keeps waiting: ``timeout`` counts only time without progress."""
    from tik_manager5.store.fs import lock as lock_mod

    _rotating_holders(lock_mod, monkeypatch, free_after=1.0)
    lock = lock_mod.FileLock(tmp_path / "p.lock", stale_after=5.0, timeout=0.3, max_wait=10.0)
    assert _acquire_in_thread(lock, 5.0) == "acquired"


def test_lock_wait_is_bounded_by_max_wait(tmp_path, monkeypatch):
    from tik_manager5.store.fs import lock as lock_mod

    _rotating_holders(lock_mod, monkeypatch, free_after=60.0)
    lock = lock_mod.FileLock(tmp_path / "p.lock", stale_after=5.0, timeout=0.3, max_wait=0.8)
    assert isinstance(_acquire_in_thread(lock, 5.0), StoreBusy)


def test_lock_default_timeout_outlasts_an_smb_lease_break(tmp_path):
    from tik_manager5.store.fs import lock as lock_mod

    lock = lock_mod.FileLock(tmp_path / "p.lock")
    assert lock.timeout > 35.0
    assert lock.max_wait >= lock.timeout


def test_a_long_wait_never_overflows_its_backoff(tmp_path, monkeypatch):
    """A waiter that tries more than a thousand times (a crowded NAS, waits of minutes)
    keeps backing off: 0.001 * 2**attempt once overflowed a float after ~1024 tries."""
    from tik_manager5.store.fs import lock as lock_mod

    held = tmp_path / "p.lock"
    held.write_bytes(b'{"token": "someone else"}')
    monkeypatch.setattr(lock_mod.time, "sleep", lambda _s: None)
    lock = lock_mod.FileLock(held, stale_after=3600.0, timeout=1.5)
    assert isinstance(_acquire_in_thread(lock, 30.0), StoreBusy)
