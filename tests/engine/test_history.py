"""A record's history: who changed what, from which machine, in causal order (TM5-125)."""

from __future__ import annotations

from .conftest import ANIL


def test_history_lists_creation_then_changes_by_actor_and_supersedes(engine, make_engine, shot):
    task = shot["task"]
    engine.rename(task.id, "anim2")
    other = make_engine(ANIL)
    other.refresh()
    other.rename(task.id, "anim3")  # supersedes Arda's rename
    engine.refresh()
    engine.annotate(task.id, "tag", ["hero"])
    entries = engine.history(task.id)
    assert [e["change"] for e in entries] == ["created", "changed", "changed", "changed"]
    labels = [(e["field"], e["value"], e["by"]) for e in entries[1:]]
    assert labels[0] == ("label", "anim2", "arda")
    assert labels[1] == ("label", "anim3", ANIL.id)  # after the one it superseded
    assert entries[1]["current"] is False and entries[2]["current"] is True
    assert all(e["host"] and e["actor"] for e in entries)


def test_concurrent_changes_are_marked_not_sorted_by_clock(engine, make_engine, shot):
    from tik_manager5.core.records import Record

    task = shot["task"]
    other = make_engine(ANIL)
    # Two machines rename at once: neither annotation supersedes the other.
    for writer, name in ((engine, "mine"), (other, "theirs")):
        body = {"field": "label", "value": name, "supersedes": []}
        writer.ctx.write(Record.new("annotation", task.id, writer.principal.id, body))
    engine.annotate(task.id, "tag", ["after both"])  # sees and follows both
    engine.refresh()
    entries = engine.history(task.id)[1:]
    labels = [e for e in entries if e["field"] == "label"]
    assert {e["value"] for e in labels} == {"mine", "theirs"}
    assert all(e["concurrent"] for e in labels)
    assert not next(e for e in entries if e["field"] == "tag")["concurrent"]


def _chain(target_id: str, fields: list[str], who: str = "arda", host: str = "desk"):
    import dataclasses

    from tik_manager5.core.records import Record

    out = []
    for i, field in enumerate(fields):
        record = Record.new("annotation", target_id, who, {"field": field}, host=host)
        out.append(dataclasses.replace(record, created_at=f"2026-01-01T00:00:{i:06d}Z"))
    return out


def test_a_long_chain_of_one_actors_changes_never_overflows_the_stack(shot):
    from tik_manager5.engine.history import causal_order

    task = shot["task"]
    chain = _chain(task.id, [f"setting.s.k{i % 20}" for i in range(1499)] + ["label"])
    # history() visits fields in sorted order, so the last write (label) comes first.
    for given in (sorted(chain, key=lambda r: r.body["field"]), list(reversed(chain))):
        ordered = causal_order(given)
        assert [r.id for r, _c in ordered] == [r.id for r in chain]
        assert not any(c for _r, c in ordered)


def test_a_supersedes_cycle_still_lists_every_change(shot):
    import dataclasses

    from tik_manager5.engine.history import causal_order

    task = shot["task"]
    a, b, c = (_chain(task.id, ["label"], who=who, host=who)[0] for who in ("x", "y", "z"))
    # Hand-written records that supersede each other in a ring: nothing comes first.
    a, b, c = (
        dataclasses.replace(r, body={"field": "label", "supersedes": [s.id]})
        for r, s in ((a, c), (b, a), (c, b))
    )
    ordered = causal_order([a, b, c])
    assert {r.id for r, _c in ordered} == {a.id, b.id, c.id}
    assert all(c for _r, c in ordered)
