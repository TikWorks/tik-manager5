import threading

import pytest

from tik_manager5.core import canonical
from tik_manager5.core.errors import SchemaTooNew
from tik_manager5.core.ids import _uuid7_polyfill, derived_id, id_timestamp_ms, is_id, new_id
from tik_manager5.core.records import SCHEMA_VERSION, Record


def test_new_id_is_uuid7_string():
    value = new_id()
    assert is_id(value)
    assert value == value.lower()


def test_polyfill_is_monotonic_within_a_thread():
    ids = [_uuid7_polyfill() for _ in range(5000)]
    assert ids == sorted(ids)
    assert len(set(ids)) == len(ids)
    assert all(is_id(str(i)) for i in ids)


def test_ids_unique_across_threads():
    out: list[str] = []
    lock = threading.Lock()

    def work():
        local = [new_id() for _ in range(2000)]
        with lock:
            out.extend(local)

    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(out)) == len(out)


def test_id_timestamp_is_recent():
    import time

    assert abs(id_timestamp_ms(new_id()) - time.time() * 1000) < 60_000


def test_canonical_is_stable():
    assert canonical.dumps({"b": 1, "a": "ü"}) == '{"a":"ü","b":1}\n'.encode()
    assert canonical.content_hash({"a": 1, "b": 2}) == canonical.content_hash({"b": 2, "a": 1})


def test_record_roundtrip_and_revision():
    rec = Record.new("category", new_id(), "arda", {"name": "Animation"})
    again = Record.from_dict(canonical.loads(canonical.dumps(rec.to_dict())))
    assert again == rec
    assert again.revision == rec.revision


def test_record_rejects_bad_kind_and_ids():
    with pytest.raises(ValueError):
        Record.new("nope", None, "arda")
    with pytest.raises(ValueError):
        Record.new("task", "123", "arda")


def test_record_refuses_newer_schema():
    data = Record.new("project", None, "arda").to_dict()
    data["schema_version"] = SCHEMA_VERSION + 1
    with pytest.raises(SchemaTooNew):
        Record.from_dict(data)


def test_record_refuses_an_unknown_kind_but_a_missing_one_is_damage():
    data = Record.new("project", None, "arda").to_dict()
    with pytest.raises(SchemaTooNew):  # a newer TM5's kind
        Record.from_dict({**data, "kind": "future_kind"})
    for damaged in ({**data, "kind": None}, {**data, "kind": ""}, {**data, "kind": 3}):
        with pytest.raises(ValueError):
            Record.from_dict(damaged)
    del data["kind"]
    with pytest.raises(KeyError):
        Record.from_dict(data)


def test_derived_id_is_a_deterministic_uuid7():
    parent = new_id()
    child = derived_id(parent, "publish")
    assert is_id(child)
    assert child == derived_id(parent, "publish")  # every writer computes the same id
    assert child != derived_id(parent, "other") and child != derived_id(new_id(), "publish")
    assert id_timestamp_ms(child) == id_timestamp_ms(parent)
    with pytest.raises(ValueError):
        derived_id("not-an-id", "publish")
