"""``tik publish`` (TM5-109): a work version published headless, in its DCC's batch
interpreter, with the same gates and hooks as the DCC's Publish button."""

from __future__ import annotations

import json
import os
import sys
import textwrap
import time
from pathlib import Path

import pytest

from tik_manager5.cli import main
from tik_manager5.engine import Engine, Principal
from tik_manager5.headless import (
    BatchCommand,
    HeadlessError,
    batch_command,
    batch_python,
    run_batch,
)

CHECKS = """
from pathlib import Path

from tik_manager5.plugins import Extractor, Hook, ValidationResult, Validator


class NotEmpty(Validator):
    name = "not_empty"
    label = "Not empty"

    def check(self, context):
        text = Path(context.dcc.get_scene_file()).read_text()
        if "TODO" in text:
            return ValidationResult.failed("The scene still says TODO.")
        return ValidationResult.ok("The scene has content.")


class TextCopy(Extractor):
    name = "text_copy"
    role = "text"
    extensions = (".txt",)

    def extract(self, output_dir, context):
        path = Path(output_dir) / (context.name + ".txt")
        path.write_text(Path(context.dcc.get_scene_file()).read_text())
        return [self.element(path)]


class Freeze(Hook):
    label = "Delivery freeze"
    records = ("publish_version",)

    def pre(self, event):
        if (Path(event.engine.project_root if event.engine else ".") / "FROZEN").exists():
            self.veto("deliveries are frozen")
        if event.context is not None and "FREEZE" in Path(
            event.context.dcc.get_scene_file()
        ).read_text():
            self.veto("the scene asks for a freeze")
"""


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "show"
    engine = Engine.open(root, Principal("arda"))
    proj = engine.create_project("Show")
    task = engine.create_task(proj.id, "notes", ["Docs"])
    (category,) = engine.children(task.id, "category")
    source = tmp_path / "brief.txt"
    source.write_text("the brief")
    work, work_version, _ = engine.create_work_from_file(category.id, "brief", source)
    return {"root": root, "engine": engine, "category": category, "work": work, "wv": work_version}


def test_a_standalone_work_publishes_headless(project, capsys):
    root, wv = project["root"], project["wv"]
    code = main(["publish", wv.id, "--project", str(root), "--notes", "From the farm", "--json"])
    out = capsys.readouterr()
    assert code == 0, out
    result = json.loads(out.out)
    assert result["ok"] and result["number"] == 1
    engine = Engine.open(root, Principal("arda"))
    (publish,) = engine.index.records("publish")
    (pv,) = engine.index.publish_versions(publish.id)
    assert pv.body["notes"] == "From the farm" and pv.body["work_version_id"] == wv.id


def test_the_scene_file_or_the_work_names_the_work_version(project, capsys):
    root, wv, work = project["root"], project["wv"], project["work"]
    scene = root / wv.body["scene_path"]
    assert main(["publish", str(scene), "--dry-run"]) == 0
    dry = capsys.readouterr().out
    assert f"--work-version {wv.id}" in dry and "-m tik_bridge.batch publish" in dry
    assert main(["publish", work.id, "--project", str(root), "--dry-run"]) == 0
    assert f"--work-version {wv.id}" in capsys.readouterr().out


def test_same_gates_as_the_dcc_a_check_blocks_and_ignore_needs_a_reason(project, capsys):
    root, engine, wv = project["root"], project["engine"], project["wv"]
    folder = root / ".tik" / "plugins"
    folder.mkdir(parents=True)
    (folder / "checks.py").write_text(textwrap.dedent(CHECKS))
    engine.set_setting(
        "categories", "Docs", {"type": "", "validations": ["not_empty"], "extracts": ["text_copy"]}
    )
    (root / wv.body["scene_path"]).write_text("TODO: write it")
    base = ["publish", wv.id, "--project", str(root), "--notes", "n"]

    assert main(base) == 1
    out = capsys.readouterr()
    assert "nothing was published" in out.out.lower()

    assert main(base + ["--ignore", "not_empty"]) == 1
    assert "Say why not_empty may be ignored" in capsys.readouterr().out

    assert main(base + ["--ignore", "not_empty=the client wants it as is", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    pv = Engine.open(root, Principal("arda")).get(result["publish_version_id"])
    (check,) = pv.body["validations"]
    assert check["state"] == "failed" and check["ignored"]
    assert check["reason"] == "the client wants it as is"
    assert [e["role"] for e in pv.body["elements"]] == ["text"]
    assert [s["id"] for s in pv.body["workflow"]["steps"]] == ["not_empty", "freeze", "text_copy"]


def test_a_hook_veto_reads_the_same_headless(project, capsys):
    root, engine, wv = project["root"], project["engine"], project["wv"]
    folder = root / ".tik" / "plugins"
    folder.mkdir(parents=True)
    (folder / "checks.py").write_text(textwrap.dedent(CHECKS))
    engine.set_setting(
        "categories", "Docs", {"type": "", "validations": ["not_empty"], "extracts": ["text_copy"]}
    )
    (root / wv.body["scene_path"]).write_text("FREEZE please")
    assert main(["publish", wv.id, "--project", str(root)]) == 1
    out = capsys.readouterr().out
    assert "Delivery freeze stopped the publish: the scene asks for a freeze." in out
    assert not Engine.open(root, Principal("arda")).index.records("publish")


def test_an_unknown_work_version_cannot_start(project, capsys):
    assert main(["publish", "nope", "--project", str(project["root"])]) == 2
    assert "no work version or work 'nope'" in capsys.readouterr().err


class _Install:
    def __init__(self, version, folder):
        self.version = version
        self.install_dir = folder
        self.executable = folder / "bin" / "maya"


def test_the_batch_interpreter_is_found_beside_the_dcc(tmp_path, monkeypatch):
    monkeypatch.delenv("TIK_MAYA_BATCH", raising=False)
    exe = ".exe" if sys.platform == "win32" else ""
    installs = []
    for version in ("2026", "2025"):
        folder = tmp_path / f"maya{version}"
        (folder / "bin").mkdir(parents=True)
        (folder / "bin" / f"mayapy{exe}").write_text("")
        installs.append(_Install(version, folder))

    def found(dcc):
        return installs

    newest = batch_python("maya", detect=found, env={})
    assert newest == str(tmp_path / "maya2026" / "bin" / f"mayapy{exe}")
    pinned = batch_python("maya", "2025", detect=found, env={})
    assert pinned == str(tmp_path / "maya2025" / "bin" / f"mayapy{exe}")
    assert batch_python("maya", detect=found, env={"TIK_MAYA_BATCH": "/x/mayapy"}) == "/x/mayapy"
    assert batch_python("maya", detect=found, python="/y/mayapy") == "/y/mayapy"
    with pytest.raises(HeadlessError, match="no mayapy found for maya"):
        batch_python("maya", detect=lambda d: [], env={})
    with pytest.raises(HeadlessError, match="cannot publish photoshop headless"):
        batch_python("photoshop", env={})


def test_each_dcc_runs_the_batch_module_its_own_way():
    maya = batch_command("maya", ["publish"], "/m/mayapy", env={})
    assert maya.argv == ["/m/mayapy", "-m", "tik_bridge.batch", "publish"]
    bridge = Path(maya.env["PYTHONPATH"].split(":" if sys.platform != "win32" else ";")[0])
    assert (bridge / "tik_bridge" / "batch.py").is_file()
    nuke = batch_command("nuke", ["publish"], "/n/Nuke15.1", env={})
    assert nuke.argv[:2] == ["/n/Nuke15.1", "-t"] and nuke.argv[2].endswith("batch.py")
    blender = batch_command("blender", ["publish"], "/b/blender", env={})
    assert blender.argv[:4] == ["/b/blender", "-b", "--python-use-system-env", "--python"]
    assert blender.argv[-2:] == ["--", "publish"]


def test_the_sidecar_publishes_without_a_dcc(project):
    from tik_manager5.sidecar.api import Dispatcher, SidecarApi

    root, wv = project["root"], project["wv"]
    rpc = Dispatcher(SidecarApi(Principal("arda")))
    handle = rpc.call("project.open", {"project_root": str(root)})["handle"]
    done = rpc.call(
        "publish_versions.headless",
        {"handle": handle, "work_version_id": wv.id, "notes": "from the hub"},
    )
    assert done["ok"] and done["number"] == 1 and done["returncode"] == 0, done
    pv = rpc.call("records.get", {"handle": handle, "record_id": done["publish_version_id"]})
    assert pv["body"]["notes"] == "from the hub"


def test_the_programmatic_publish(project):
    from tik_manager5.headless import publish_headless

    lines = []
    done = publish_headless(project["engine"], project["wv"].id, notes="api", echo=lines.append)
    assert done.ok and done.result["number"] == 1, done.output
    with pytest.raises(HeadlessError, match="is a work, not a work version"):
        publish_headless(project["engine"], project["work"].id)


def _standalone(code):
    argv = [sys.executable, "-c", code]
    return BatchCommand(argv=argv, env=dict(os.environ), dcc="standalone", python=sys.executable)


def test_a_hung_batch_run_is_stopped_at_its_timeout():
    # A hung interpreter (a licence prompt) never closes its output.
    hung = _standalone("import time; print('start', flush=True); time.sleep(60)")
    start = time.monotonic()
    done = run_batch(hung, timeout=0.5)
    assert time.monotonic() - start < 20
    assert not done.ok and "did not finish within 0.5s" in done.message
    assert "start" in done.output
    quick = run_batch(_standalone("print('hi')"), timeout=30)
    assert quick.returncode == 0 and "hi" in quick.output


def test_a_batch_interpreter_that_is_not_there_cannot_start(project, capsys, tmp_path):
    missing = str(tmp_path / "missing" / "mayapy")
    command = BatchCommand(argv=[missing, "-c", "pass"], env={}, dcc="maya", python=missing)
    with pytest.raises(HeadlessError, match="cannot run .*TIK_MAYA_BATCH"):
        run_batch(command)
    root, wv = project["root"], project["wv"]
    assert main(["publish", wv.id, "--project", str(root), "--python", missing]) == 2
    assert "cannot run" in capsys.readouterr().err


def test_a_newcomer_publishes_as_the_batch_resolves_them(tmp_path, capsys, monkeypatch):
    """A login that is not a studio person yet acts as its newcomer principal, and only an
    asked-for ``--user`` is passed on to the batch (decision 0013)."""
    import argparse

    from tik_manager5.commands import _common
    from tik_manager5.commands.publish import resolve
    from tik_manager5.engine import identity as identity_module
    from tik_manager5.engine.people import newcomer_id
    from tik_manager5.engine.settings import UserSettings

    login = {"login": "arda"}
    monkeypatch.delenv("TIK_USER", raising=False)
    monkeypatch.setattr(identity_module, "os_login", lambda: login["login"])
    studio = tmp_path / "x_common"
    studio.mkdir()
    assert main(["studio", "init", str(studio), "--name", "Studio X"]) == 0
    UserSettings.load().set("general", "studio_folder", str(studio))
    root = tmp_path / "show"
    assert main(["init", str(root), "--name", "Show"]) == 0
    engine = _common.open_engine(root)
    task = engine.create_task(engine.index.records("project")[0].id, "notes", ["Docs"])
    (category,) = engine.children(task.id, "category")
    source = tmp_path / "brief.txt"
    source.write_text("the brief")
    _, wv, _ = engine.create_work_from_file(category.id, "brief", source)
    capsys.readouterr()

    login["login"] = "newbie"
    argv = ["publish", wv.id, "--project", str(root), "--python", sys.executable, "--dry-run"]
    assert main(argv) == 0
    assert "--user" not in capsys.readouterr().out
    args = argparse.Namespace(work_version=wv.id, project=str(root), user=None)
    assert resolve(args)[0].principal.id == newcomer_id("newbie")
    assert main([*argv, "--user", "arda"]) == 1
    assert "guardrails mode" in capsys.readouterr().err


def test_blender_from_the_microsoft_store_does_not_run_headless(tmp_path):
    """Its launcher passes on no output, and the outcome is read from the output."""
    from tik_manager5.integrations.detect import DccInstall

    store = DccInstall(
        "blender", "5.3", tmp_path / "blender-launcher.exe", tmp_path, source="Microsoft Store"
    )
    usual = DccInstall("blender", "4.2", tmp_path / "blender.exe", tmp_path, source="registry")
    with pytest.raises(HeadlessError, match="Microsoft Store"):
        batch_python("blender", detect=lambda dcc: [store], env={})
    assert batch_python("blender", detect=lambda dcc: [store, usual], env={}) == str(
        usual.executable
    )
