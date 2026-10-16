"""Export Selection as Work (TM5-150): a work version of only what is selected."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest

from .conftest import FakeSceneHandler


@dataclass
class SelectingHandler(FakeSceneHandler):
    picked: list[str] = field(default_factory=list)
    can_save_selection: bool = True

    def selection_count(self) -> int:
        return len(self.picked)

    def save_selection(self, abs_path: str) -> str:
        Path(abs_path).write_text("selection: " + ", ".join(self.picked))
        self.saved.append(abs_path)
        return abs_path


def test_a_selection_becomes_a_work_version_that_says_so(engine, shot, handler):
    opened = engine.new_work_version(shot["work"].id, handler)
    selecting = SelectingHandler(picked=["lamp"])
    record = engine.new_work_version(
        shot["work"].id, selecting, "props only", derived_from=opened.id, selection=True
    )
    assert record.body["scope"] == "selection" and record.body["number"] == 2
    assert record.body["derived_from"] == opened.id
    assert (engine.project_root / record.body["scene_path"]).read_text() == "selection: lamp"
    assert "scope" not in opened.body


def test_no_number_is_burned_when_the_selection_cannot_be_saved(engine, shot, handler):
    with pytest.raises(ValueError, match="cannot export the selection"):
        engine.new_work_version(shot["work"].id, handler, selection=True)
    with pytest.raises(ValueError, match="cannot export the selection"):
        engine.new_work_version(
            shot["work"].id, SelectingHandler(can_save_selection=False), selection=True
        )
    with pytest.raises(ValueError, match="Nothing is selected"):
        engine.new_work_version(shot["work"].id, SelectingHandler(), selection=True)
    record = engine.new_work_version(
        shot["work"].id, SelectingHandler(picked=["a"]), selection=True
    )
    assert record.body["number"] == 1
    assert engine.abandoned_claims(shot["work"].id) == []
