"""Save Folder as Work, Publish Snapshot and Direct Publish, as the hub calls them (TM5-107)."""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

import pytest

from tik_manager5.sidecar.api import Dispatcher
from tik_manager5.workflows import Condition, Step, Workflow, WorkflowLibrary

SIZE_CHECK = '''
from pathlib import Path

from tik_manager5.plugins import ValidationResult, Validator


class SizeCheck(Validator):
    """Delivered files must not be empty."""

    name = "size_check"
    label = "Size Check"
    dcc = "*"

    def check(self, context):
        path = Path(context.dcc.get_scene_file())
        files = [path] if path.is_file() else [p for p in path.rglob("*") if p.is_file()]
        empty = [p.name for p in files if p.stat().st_size == 0]
        if empty:
            return ValidationResult.failed("Empty files: " + ", ".join(empty), ignorable=False)
        return ValidationResult.ok("%d files, none empty." % len(files))
'''


def _error(rpc: Dispatcher, method: str, params: dict) -> dict:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    return json.loads(rpc.handle_bytes(body.encode()))["error"]


@pytest.fixture
def delivery(tmp_path_factory):
    folder = tmp_path_factory.mktemp("vendor") / "SH010_plate"
    folder.mkdir()
    for frame in (1001, 1002, 1003):
        (folder / f"plate.{frame}.exr").write_bytes(b"exr")
    return folder


@pytest.fixture
def checked(opened, tmp_path):
    """The Animation category runs a validator that needs no DCC, and one that does."""
    plugins = tmp_path / ".tik" / "plugins"
    plugins.mkdir(parents=True)
    (plugins / "size_check.py").write_text(textwrap.dedent(SIZE_CHECK))
    c = opened["call"]
    c(
        "settings.set",
        scope="project",
        section="categories",
        key="Animation",
        value={"type": "shot", "validations": ["size_check", "turtle"], "extracts": []},
    )
    return opened


def test_a_folder_becomes_a_work_and_its_snapshot_publish(checked, delivery):
    c = checked["call"]
    made = c(
        "works.create_from_file",
        category_id=checked["category"]["id"],
        name="plate",
        file_path=str(delivery),
        vendor="ACME Scans",
    )
    wv = made["work_version"]
    assert made["work"]["body"]["dcc"] == "standalone" and wv["body"]["folder"] is True
    assert wv["body"]["delivery"]["vendor"] == "ACME Scans"
    published = c("publish_versions.snapshot", work_version_id=wv["id"], notes="Plate v1")
    body = published["publish_version"]["body"]
    assert body["snapshot"]["delivery"]["vendor"] == "ACME Scans"
    states = {v["plugin"]: v["state"] for v in body["validations"]}
    assert states == {"size_check": "ok", "turtle": "unavailable"}
    (element,) = body["elements"]
    assert element["role"] == "snapshot" and element["sequence"]["count"] == 3


def test_a_failed_validator_stops_the_snapshot(checked, delivery, rpc):
    (delivery / "plate.1002.exr").write_bytes(b"")
    c = checked["call"]
    error = _error(
        rpc,
        "works.direct_publish",
        {
            "handle": checked["handle"],
            "category_id": checked["category"]["id"],
            "name": "plate",
            "file_path": str(delivery),
            "notes": "Plate v1",
        },
    )
    assert "Empty files: plate.1002.exr" in error["message"]
    # Checked before anything was copied: no work, no work version.
    works = c("records.children", parent_id=checked["category"]["id"], kind="work")["records"]
    assert [w["body"]["name"] for w in works] == ["anim_Animation_main"]


def test_direct_publish_needs_notes_before_copying(checked, delivery, rpc):
    error = _error(
        rpc,
        "works.direct_publish",
        {
            "handle": checked["handle"],
            "category_id": checked["category"]["id"],
            "name": "plate",
            "file_path": str(delivery),
            "notes": " ",
        },
    )
    assert "needs notes" in error["message"]
    works = checked["call"]("records.children", parent_id=checked["category"]["id"], kind="work")
    assert [w["body"]["name"] for w in works["records"]] == ["anim_Animation_main"]


def test_direct_publish_of_a_file(checked, tmp_path):
    brief = tmp_path / "brief.pdf"
    brief.write_bytes(b"%PDF client brief")
    c = checked["call"]
    made = c(
        "works.direct_publish",
        category_id=checked["category"]["id"],
        name="brief",
        file_path=str(brief),
        notes="Client brief",
        vendor="Client",
    )
    assert made["publish_version"]["body"]["work_version_id"] == made["work_version"]["id"]
    assert Path(made["work_version"]["body"]["scene_path"]).suffix == ".pdf"


def _direct(checked, delivery):
    return {
        "handle": checked["handle"],
        "category_id": checked["category"]["id"],
        "name": "plate",
        "file_path": str(delivery),
        "notes": "Plate v1",
    }


@pytest.fixture
def workflow_checked(checked, tmp_path):
    """The category's selected workflow file asks for other checks than its lists."""
    package_check = SIZE_CHECK.replace("SizeCheck", "PackCheck").replace("size_check", "pack_check")
    package_check = package_check.replace('dcc = "*"', 'dcc = "*"\n    target = "package"')
    (tmp_path / ".tik" / "plugins" / "pack_check.py").write_text(package_check)
    cache_check = SIZE_CHECK.replace("SizeCheck", "CacheCheck").replace("size_check", "cache_check")
    (tmp_path / ".tik" / "plugins" / "cache_check.py").write_text(cache_check)
    never = Condition("metadata", "no_such_key", "equals", "x")
    WorkflowLibrary.for_metadata_root(tmp_path / ".tik").write(
        Workflow(
            name="plates",
            dcc="maya",
            steps=(
                Step("scene", "source", kind="extractor"),
                Step("maya_only", "ngons", kind="validator"),
                Step("size_off", "size_check", kind="validator", when=never),
                Step("size", "size_check", kind="validator"),
                Step("pack", "pack_check", kind="validator", after=("scene",)),
                Step("cache", "cache_check", kind="validator", requires=("alembic",)),
            ),
        )
    )
    checked["call"](
        "metadata.set",
        record_id=checked["category"]["parent_id"],
        key="publish_workflow",
        value="plates",
    )
    return checked


def test_a_direct_publish_runs_the_selected_workflows_checks(workflow_checked, delivery):
    params = _direct(workflow_checked, delivery)
    del params["handle"]
    made = workflow_checked["call"]("works.direct_publish", **params)
    recorded = made["publish_version"]["body"]["validations"]
    assert [(v["plugin"], v["state"]) for v in recorded] == [
        ("ngons", "unavailable"),
        ("size_check", "ok"),
        ("pack_check", "skipped"),
        ("cache_check", "skipped"),
    ]


def test_a_failed_check_of_the_workflow_stops_a_direct_publish(workflow_checked, delivery, rpc):
    (delivery / "plate.1002.exr").write_bytes(b"")
    error = _error(rpc, "works.direct_publish", _direct(workflow_checked, delivery))
    assert "Empty files: plate.1002.exr" in error["message"]


GATE = """
from tik_manager5.plugins import Hook


class DeliveryGate(Hook):
    label = "Delivery gate"
    records = ("publish_version",)

    def pre(self, event):
        if "draft" in str(event.info.get("notes", "")).lower():
            self.veto("drafts are not delivered")
"""


def test_a_hook_veto_reaches_the_hub_as_its_own_error(opened, delivery, rpc, tmp_path):
    """TM5-170: a project hook stops a snapshot publish before a number is claimed; the
    hub gets -32030 with the hook's own words."""
    plugins = tmp_path / ".tik" / "plugins"
    plugins.mkdir(parents=True)
    (plugins / "gate.py").write_text(textwrap.dedent(GATE))
    c = opened["call"]
    made = c(
        "works.create_from_file",
        category_id=opened["category"]["id"],
        name="plate",
        file_path=str(delivery),
    )
    params = {
        "handle": opened["handle"],
        "work_version_id": made["work_version"]["id"],
        "notes": "Draft plate",
    }
    error = _error(rpc, "publish_versions.snapshot", params)
    assert error["code"] == -32030
    assert error["message"] == "Delivery gate stopped the publish: drafts are not delivered"
    assert error["data"]["hook"] == "deliverygate"
    assert error["data"]["reason"] == "drafts are not delivered"
    published = c(
        "publish_versions.snapshot", work_version_id=params["work_version_id"], notes="v1"
    )
    assert published["publish_version"]["body"]["number"] == 1
