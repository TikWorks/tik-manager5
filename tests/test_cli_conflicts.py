"""``tik conflicts ROOT [PATH]``: concurrent edits, in plain words."""

from __future__ import annotations

import json

from tik_manager5.cli import main
from tik_manager5.engine import Engine, Principal


def _run(capsys, *argv):
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out, err


def _concurrent_renames(root, monkeypatch, path_label="SH0010"):
    """Arda and Adam rename the same shot on two machines that had not synced yet."""
    arda = Engine.open(root, Principal("arda"), host="ws1")
    adam = Engine.open(root, Principal("adam"), host="ws2")
    (shot,) = [r for r in arda.index.records("subproject") if arda.label(r.id) == path_label]
    with monkeypatch.context() as m:
        for eng in (arda, adam):
            m.setattr(eng.ctx.index, "refresh", lambda: None)
        a = arda.rename(shot.id, "Hero")
        b = adam.rename(shot.id, "Villain")
    return shot, max([a, b], key=lambda r: r.id).body["value"]


def test_lists_conflicts_in_plain_words(tmp_path, capsys, monkeypatch):
    root = tmp_path / "show"
    _run(capsys, "init", root, "--name", "Show")
    _run(capsys, "create", "subproject", root, "Shots/SQ010/SH0010", "--type", "shot")
    _run(capsys, "create", "subproject", root, "Assets/Tree", "--type", "asset")

    code, out, _ = _run(capsys, "conflicts", root)
    assert code == 0 and out.strip() == "No conflicts in Show."

    _, shown = _concurrent_renames(root, monkeypatch)
    code, out, _ = _run(capsys, "conflicts", root)
    assert code == 0
    lines = out.splitlines()
    assert lines[0] == "1 conflict in Show:"
    assert lines[1] == f"  Show / Shots / SQ010 / {shown} (subproject)"
    assert lines[2] == (
        "    Renamed to “Villain” by adam and to “Hero” by arda at the same time; "
        f"showing “{shown}”."
    )
    assert "Resolve…" in lines[3]

    code, out, _ = _run(capsys, "conflicts", root, "Shots/SQ010")
    assert out.splitlines()[0] == "1 conflict in Show / Shots / SQ010:"
    code, out, _ = _run(capsys, "conflicts", root, "Assets")
    assert out.strip() == "No conflicts in Show / Assets."

    code, out, _ = _run(capsys, "conflicts", root, "--json")
    (doc,) = json.loads(out)
    assert doc["field"] == "label" and {v["value"] for v in doc["values"]} == {"Hero", "Villain"}

    # Renaming again, having seen both, settles it.
    _run(capsys, "rename", root, f"Shots/SQ010/{shown}", "Settled", "--user", "arda")
    code, out, _ = _run(capsys, "conflicts", root)
    assert out.strip() == "No conflicts in Show."


def test_unknown_path_is_an_error(tmp_path, capsys):
    root = tmp_path / "show"
    _run(capsys, "init", root, "--name", "Show")
    code, _, err = _run(capsys, "conflicts", root, "Nope")
    assert code != 0 and "nothing named 'Nope'" in err
