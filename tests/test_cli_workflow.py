"""``tik workflow``: list, init, show, check, format, run, select, which."""

from __future__ import annotations

import json
import textwrap

import pytest

from tik_manager5.cli import main

PLUGINS = """
from pathlib import Path

from tik_manager5.plugins import Extractor, ValidationResult, Validator


class Names(Validator):
    def check(self, context):
        if context.metadata.get("fail"):
            return ValidationResult.failed("Bad names.")
        return ValidationResult.ok("Names are fine.")


class Copy(Extractor):
    role = "scene"

    def extract(self, output_dir, context):
        path = Path(output_dir) / "scene.txt"
        path.write_text("scene of " + context.category)
        return [self.element(path)]


class Check(Validator):
    target = "package"
    requires = ("scene",)

    def check(self, context):
        return ValidationResult.ok()
"""


def _run(capsys, *argv):
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out, err


@pytest.fixture
def show(tmp_path, capsys):
    root = tmp_path / "show"
    _run(capsys, "init", root, "--name", "Show")
    _run(capsys, "create", "subproject", root, "Assets/Hero", "--type", "asset")
    _run(capsys, "create", "task", root, "Assets/Hero/model", "--categories", "Model,Rig")
    plugins = tmp_path / "plugins"
    plugins.mkdir()
    (plugins / "studio.py").write_text(textwrap.dedent(PLUGINS))
    return root, plugins


def _p(plugins):
    return ["--plugins", plugins, "--no-entry-points"]


def test_init_list_show_and_check(show, capsys):
    root, plugins = show
    code, out, _ = _run(capsys, "workflow", "list", root)
    assert code == 0 and "(none; publishes use the built-in default)" in out

    code, out, err = _run(capsys, "workflow", "init", root, "model", "--dcc", "maya", *_p(plugins))
    assert code == 0, err
    path = root / ".tik" / "workflows" / "model.json"
    assert out.startswith(f"Wrote {path} (3 step(s)).")
    data = json.loads(path.read_text())
    assert [s["id"] for s in data["steps"]] == ["names", "copy", "check"]
    assert data["dcc"] == "maya"

    code, out, _ = _run(capsys, "workflow", "init", root, "model", "--empty")
    assert code == 1  # exists already

    code, out, _ = _run(capsys, "workflow", "list", root)
    assert "model: v1, 3 step(s), sha256:" in out
    assert "default: built-in" in out

    code, out, _ = _run(capsys, "workflow", "show", root, "model")
    assert code == 0
    assert "  1. names: validator names" in out and "  3. check: validator check" in out

    code, out, _ = _run(capsys, "workflow", "check", root, *_p(plugins))
    assert code == 0 and out.strip() == "model: ok"
    code, out, _ = _run(capsys, "workflow", "check", root, "--structure-only")
    assert code == 0


def test_a_misnamed_workflow_file_is_an_error_row_not_a_crash(show, capsys):
    root, plugins = show
    _run(capsys, "workflow", "init", root, "model", "--dcc", "maya", *_p(plugins))
    (root / ".tik" / "workflows" / "Rig.json").write_text("{}")  # misnamed: capital R
    code, out, _ = _run(capsys, "workflow", "list", root, "--json")
    assert code == 0
    rows = {r["name"]: r["errors"] for r in json.loads(out)["workflows"]}
    assert rows == {"Rig": 1, "model": 0}
    code, out, _ = _run(capsys, "workflow", "check", root, *_p(plugins))
    assert code == 1 and "Rig: errors" in out and "model: ok" in out
    code, out, _ = _run(capsys, "workflow", "format", root)
    assert code == 1 and "Rig: not rewritten" in out


def test_check_reports_broken_wiring_and_unknown_plugins(show, capsys):
    root, plugins = show
    folder = root / ".tik" / "workflows"
    folder.mkdir()
    (folder / "rig.json").write_text(
        json.dumps(
            {
                "name": "rig",
                "steps": [
                    {"id": "check", "plugin": "check"},
                    {"id": "copy", "plugin": "copy"},
                    {"id": "ghost", "plugin": "ghost"},
                ],
            }
        )
    )
    code, out, _ = _run(capsys, "workflow", "check", root, "rig", *_p(plugins))
    assert code == 1
    assert "rig: errors" in out
    assert "error: step 'check': requires 'scene', but no step it runs after produces it" in out
    assert "warning: step 'ghost': no validator or extractor named 'ghost' is installed" in out
    assert "warning: not in canonical formatting" in out
    code, out, _ = _run(capsys, "workflow", "check", root, "rig", "--json", *_p(plugins))
    report = json.loads(out)
    assert report["ok"] is False
    assert {p["code"] for p in report["workflows"][0]["problems"]} >= {
        "missing_input",
        "unknown_plugin",
    }
    # format rewrites a file whose graph is sound (plugins are not its business)...
    code, out, _ = _run(capsys, "workflow", "format", root)
    assert code == 0 and out.strip() == "rig: rewritten"
    # ...and refuses one whose graph is broken.
    (folder / "rig.json").write_text(
        '{"name": "rig", "steps": [{"id": "a", "plugin": "a"}, {"id": "a", "plugin": "b"}]}'
    )
    code, out, _ = _run(capsys, "workflow", "format", root)
    assert code == 1 and "rig: not rewritten" in out and "used twice" in out


def test_a_step_this_dcc_cannot_run_is_a_warning_and_listed_in_the_plan(show, capsys):
    root, plugins = show
    folder = root / ".tik" / "workflows"
    folder.mkdir()
    steps = [
        {"id": "ghost", "plugin": "ghost", "kind": "validator"},
        {"id": "copy", "plugin": "copy", "kind": "extractor"},
    ]
    (folder / "rig.json").write_text(json.dumps({"name": "rig", "steps": steps}))
    code, out, _ = _run(capsys, "workflow", "check", root, "rig", "--dcc", "maya", *_p(plugins))
    assert code == 0 and "rig: ok" in out
    assert "warning: step 'ghost': no validator named 'ghost' is installed for maya" in out
    dry_run = ["workflow", "run", root, "rig", "--dcc", "maya", "--dry-run", *_p(plugins)]
    code, out, _ = _run(capsys, *dry_run)
    assert code == 0
    assert "  1. ghost: validator ghost (after -): not available in maya" in out.splitlines()
    assert "  2. copy: extractor copy 1 (after ghost)" in out.splitlines()


def test_a_run_says_once_that_a_step_was_skipped(show, capsys, tmp_path):
    root, plugins = show
    folder = root / ".tik" / "workflows"
    folder.mkdir()
    never = {"metadata": "stage", "not_equals": "blocking"}
    steps = [
        {"id": "copy", "plugin": "copy", "kind": "extractor"},
        {"id": "again", "plugin": "copy", "kind": "extractor", "when": never, "produces": ["b"]},
    ]
    (folder / "rig.json").write_text(json.dumps({"name": "rig", "steps": steps}))
    args = ["workflow", "run", root, "rig", "--dcc", "maya", "--output", tmp_path / "out"]
    code, out, _ = _run(capsys, *args, "--metadata", "stage=blocking", *_p(plugins))
    assert code == 0, out
    assert '  again: skipped: metadata stage is "blocking".' in out.splitlines()


def test_format_rewrites_canonically(show, capsys):
    root, _plugins = show
    folder = root / ".tik" / "workflows"
    folder.mkdir()
    (folder / "loose.json").write_text('{"steps": [{"plugin": "a", "id": "a"}], "name": "loose"}')
    code, out, _ = _run(capsys, "workflow", "format", root)
    assert code == 0 and out.strip() == "loose: rewritten"
    assert (folder / "loose.json").read_text().startswith('{\n  "name": "loose",')
    code, out, _ = _run(capsys, "workflow", "format", root, "loose")
    assert out.strip() == "loose: already canonical"


def test_dry_run_and_real_run(show, capsys, tmp_path):
    root, plugins = show
    _run(capsys, "workflow", "init", root, "model", "--dcc", "maya", *_p(plugins))
    code, out, _ = _run(
        capsys, "workflow", "run", root, "model", "--dcc", "maya", "--dry-run", *_p(plugins)
    )
    assert code == 0
    assert "  1. names: validator names 1 (after -)" in out
    assert "  3. check: validator check 1 (after copy)" in out

    output = tmp_path / "out"
    args = ["workflow", "run", root, "model", "--dcc", "maya", "--output", output]
    code, out, _ = _run(capsys, *args, "--category", "Model", *_p(plugins))
    assert code == 0, out
    assert out.splitlines()[-1] == "OK"
    assert (output / "scene.txt").read_text() == "scene of Model"

    code, out, _ = _run(capsys, *args, "--metadata", "fail=true", *_p(plugins))
    assert code == 1
    assert "  names: failed: Bad names." in out and "  copy: blocked: Not run: names failed." in out

    code, out, _ = _run(capsys, "workflow", "run", root, "default", "--dry-run", *_p(plugins))
    assert code == 1  # no --dcc


def test_select_and_which(show, capsys):
    root, plugins = show
    _run(capsys, "workflow", "init", root, "model", "--dcc", "maya", *_p(plugins))
    category = "Assets/Hero/model/Model"
    code, out, _ = _run(capsys, "workflow", "which", root, category)
    assert code == 0
    assert (
        out.strip()
        == "Model publishes with 'default' (built-in default): publish_workflow is not set"
    )

    code, out, _ = _run(capsys, "workflow", "select", root, "nope")
    assert code == 1
    code, out, _ = _run(
        capsys, "workflow", "select", root, "model", "--path", "Assets", "--category", "Model"
    )
    assert code == 0, out
    assert out.strip() == (
        "Set publish_workflow on subproject 'Assets': category Model publishes with 'model'"
    )
    code, out, _ = _run(capsys, "workflow", "which", root, category)
    assert "Model publishes with 'model' (" in out and "names it for Model" in out
    code, out, _ = _run(capsys, "workflow", "which", root, "Assets/Hero/model/Rig")
    assert "'default'" in out

    _run(capsys, "workflow", "select", root, "default", "--path", "Assets", "--category", "Rig")
    code, out, _ = _run(capsys, "metadata", "show", root, "Assets", "--json")
    values = json.loads(out)["values"]
    assert values["publish_workflow"] == {"Model": "model", "Rig": "default"}
    code, out, _ = _run(capsys, "workflow", "which", root, "Assets/Hero/model")
    assert code == 1  # a task, not a category


def test_select_for_one_category_keeps_what_the_others_inherit(show, capsys):
    root, plugins = show
    _run(capsys, "workflow", "init", root, "model", "--dcc", "maya", *_p(plugins))
    _run(capsys, "workflow", "init", root, "rig", "--dcc", "maya", *_p(plugins))
    assert _run(capsys, "workflow", "select", root, "model")[0] == 0
    code, out, _ = _run(
        capsys, "workflow", "select", root, "rig", "--path", "Assets", "--category", "Rig"
    )
    assert code == 0, out
    code, out, _ = _run(capsys, "metadata", "show", root, "Assets", "--json")
    assert json.loads(out)["values"]["publish_workflow"] == {"*": "model", "Rig": "rig"}
    code, out, _ = _run(capsys, "workflow", "which", root, "Assets/Hero/model/Model")
    assert "Model publishes with 'model' (" in out
    code, out, _ = _run(capsys, "workflow", "which", root, "Assets/Hero/model/Rig")
    assert "Rig publishes with 'rig' (" in out

    # An inherited mapping is kept too.
    _run(capsys, "workflow", "select", root, "model", "--path", "Assets/Hero", "--category", "Fx")
    code, out, _ = _run(capsys, "metadata", "show", root, "Assets/Hero", "--json")
    assert json.loads(out)["values"]["publish_workflow"] == {
        "*": "model",
        "Rig": "rig",
        "Fx": "model",
    }
