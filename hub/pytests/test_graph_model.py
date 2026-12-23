"""The publish graph's model (TM5-199): a workflow document as nodes, rows and wires, and
back. Plain Python: no Qt fixture."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tik_manager5.workflows import parse_workflow, workflow_from_category
from tik_manager5_hub.graph import BOX, Graph, Wire

REPO = Path(__file__).resolve().parents[2]
PACKAGE = REPO / "hub" / "tik_manager5_hub" / "graph"
EXAMPLES = sorted((REPO / "docs" / "examples" / "workflows").glob("*.json"))


def plugin(kind, name, *, target=None, on=True, requires=(), produces=(), dccs=("maya",)):
    """One entry of ``plugins.catalog``."""
    if target is None:
        target = "scene" if kind == "validator" else ""
    return {
        "kind": kind,
        "name": name,
        "label": name.replace("_", " ").title(),
        "target": target,
        "enabled_by_default": on,
        "requires": list(requires),
        "produces": list(produces),
        "dccs": list(dccs),
    }


CATALOG = [
    plugin("validator", "ngons"),
    plugin("validator", "names", dccs=("maya", "blender")),
    plugin("validator", "scale"),
    plugin("validator", "usd_check", target="package", requires=["usd"]),
    plugin("validator", "sizes", target="package", on=False),
    plugin("extractor", "usd", produces=["usd"]),
    plugin("extractor", "alembic", produces=["alembic"]),
    plugin("extractor", "preview", produces=["preview"]),
    plugin("action", "freeze"),
]


def step(step_id, kind="extractor", **keys):
    return {"id": step_id, "plugin": keys.pop("plugin", step_id), "kind": kind, **keys}


def check(step_id, **keys):
    return step(step_id, "validator", **keys)


def document(*steps, **keys):
    return {"schema_version": 1, "name": "model", "version": 3, "steps": list(steps), **keys}


def opened(*steps, layout=None):
    return Graph.from_document(document(*steps), layout, CATALOG)


def ids(nodes):
    return [n.id for n in nodes]


CHAIN = document(check("ngons"), check("names"), step("usd"), step("alembic"))
BRANCHES = document(
    check("ngons"),
    check("names", after=["ngons"]),
    step("usd", after=["names"]),
    step("alembic", after=["names"]),
    step("freeze", "action", after=[]),
    check("usd_check", after=["usd", "alembic"]),
)
EVERY_KEY = document(
    check("ngons"),
    step("usd", settings={"frames": {"start": 1}}, produces=["usd", "usd_layer"]),
    {
        "id": "small",
        "plugin": "preview",  # no kind: the catalog knows it
        "when": {"metadata": "stage", "not_equals": "blocking"},
        "requires": ["usd_layer"],
        "produces": [],
    },
    label="Model",
    description="Written by hand.",
    dcc="maya",
)


def test_no_qt_in_the_graph_package():
    sources = sorted(PACKAGE.rglob("*.py"))
    assert sources
    for path in sources:
        assert "PySide6" not in path.read_text(encoding="utf-8"), path.name


def test_a_converted_category_opens_as_a_box_and_nodes():
    definition = {"validations": ["ngons", "names"], "extracts": ["usd", "alembic"]}
    workflow = workflow_from_category("model", "Model", definition, CATALOG)
    graph = Graph.from_document(workflow.to_dict(), None, CATALOG)

    assert (graph.name, graph.label, graph.version, graph.dcc) == ("model", "Model", 1, "*")
    assert ids(graph.rows) == ["ngons", "names"]
    assert ids(graph.nodes) == ["ngons", "names", "usd", "alembic", "usd_check"]
    assert graph.parents("ngons") == ()
    assert graph.parents("names") == ("ngons",)
    assert graph.parents("usd") == (BOX,)
    assert set(graph.wires()) == {
        Wire(BOX, "usd", "", True),
        Wire("usd", "alembic", "", True),
        Wire("usd", "usd_check", "usd", False),
        Wire("alembic", "usd_check", "", True),
    }
    assert len(graph.wires()) == 4


def test_a_node_tells_what_the_catalog_and_the_step_say():
    graph = Graph.from_document(EVERY_KEY, None, CATALOG)

    names = opened(check("names")).node("names")
    assert (names.label, names.target, names.dccs) == ("Names", "scene", ("maya", "blender"))
    assert names.known and names.row and not names.takes_files
    usd = graph.node("usd")
    assert usd.outputs == ("usd", "usd_layer")  # the step's own `produces` wins
    assert usd.settings == {"frames": {"start": 1}}
    small = graph.node("small")
    assert (small.plugin, small.kind) == ("preview", "extractor")
    assert small.inputs == small.needs == ("usd_layer",)
    assert small.outputs == ()
    assert small.condition == {"metadata": "stage", "not_equals": "blocking"}
    assert small.extra == {"produces": []}
    usd_check = opened(check("usd_check", requires=["preview", "usd"])).node("usd_check")
    assert usd_check.takes_files and not usd_check.row
    assert usd_check.inputs == ("usd", "preview")
    assert usd_check.needs == ("preview", "usd")
    with pytest.raises(KeyError):
        graph.node("gone")


def test_the_box_takes_the_leading_scene_validators_only():
    # An action, a package validator or a branch ends the run; a later check is a node.
    assert ids(opened(check("ngons"), step("usd"), check("names")).rows) == ["ngons"]
    assert ids(opened(check("ngons"), check("sizes"), check("names")).rows) == ["ngons"]
    assert ids(opened(check("ngons"), check("names", after=[])).rows) == ["ngons"]
    assert ids(opened(check("ngons", after=[]), check("names", after=["ngons"])).rows) == [
        "ngons",
        "names",
    ]
    assert opened(step("usd"), check("ngons")).rows == []
    assert opened(check("ngons", after=["usd"]), step("usd", after=[])).rows == []


def test_a_later_step_waiting_for_a_middle_validator_shortens_the_box():
    doc = document(
        check("ngons"),
        check("names"),
        check("scale"),
        step("usd", after=["names"]),
        step("alembic", after=["scale"]),
    )
    graph = Graph.from_document(doc, None, CATALOG)

    assert ids(graph.rows) == ["ngons", "names"]
    assert not graph.node("scale").row
    assert graph.parents("scale") == (BOX,)
    assert graph.parents("usd") == (BOX,)
    assert graph.parents("alembic") == ("scale",)
    assert graph.to_document() == doc
    assert parse_workflow(graph.to_document())[0].edges() == parse_workflow(doc)[0].edges()

    # A wait for the first row as well as the last leaves one row.
    graph = opened(check("ngons"), check("names"), step("usd", after=["ngons", "names"]))
    assert ids(graph.rows) == ["ngons"]
    assert graph.parents("usd") == (BOX, "names")


def test_an_unknown_plugin_is_kept():
    doc = document(
        check("ngons"),
        check("misspeled", settings={"limit": 4}),
        step("studio_tool", requires=["usd"], produces=["cache"], settings={"a": [1]}),
        {"id": "no_kind", "plugin": "who_knows"},
    )
    graph = Graph.from_document(doc, None, CATALOG)

    assert ids(graph.rows) == ["ngons", "misspeled"]
    assert [n.known for n in graph.nodes] == [True, False, False, False]
    tool = graph.node("studio_tool")
    assert (tool.label, tool.kind, tool.target) == ("studio_tool", "extractor", "")
    assert (tool.inputs, tool.outputs, tool.dccs) == (("usd",), ("cache",), ())
    assert graph.node("no_kind").kind == ""
    assert graph.to_document() == doc


def test_file_wires_come_from_the_nearest_writer():
    graph = opened(
        step("first", plugin="usd"),
        step("second", plugin="usd"),
        step("preview", requires=["usd"]),
        step("alembic", requires=["usd"]),
        step("apart", plugin="usd", after=[]),
    )
    assert set(graph.wires()) == {
        Wire("first", "second", "", True),
        Wire("second", "preview", "usd", True),  # stands for the order wire too
        Wire("second", "alembic", "usd", False),
        Wire("preview", "alembic", "", True),
    }


def test_a_package_validator_takes_its_other_files_by_order_wires():
    graph = opened(
        step("usd"),
        step("alembic", after=[]),
        check("sizes", after=["usd", "alembic"]),
        check("usd_check", after=["usd", "alembic"]),
    )
    assert set(graph.wires()) == {
        Wire("usd", "sizes", "", True),
        Wire("alembic", "sizes", "", True),
        Wire("usd", "usd_check", "usd", True),
        Wire("alembic", "usd_check", "", True),
    }


def test_a_file_written_by_a_row_comes_from_the_box():
    graph = opened(
        check("ngons", produces=["report"]),
        check("names"),
        step("usd", requires=["report"]),
        step("alembic", requires=["report"]),
    )
    assert set(graph.wires()) == {
        Wire(BOX, "usd", "report", True),
        Wire(BOX, "alembic", "report", False),
        Wire("usd", "alembic", "", True),
    }


@pytest.mark.parametrize(
    "doc",
    [json.loads(p.read_text(encoding="utf-8")) for p in EXAMPLES] + [CHAIN, BRANCHES, EVERY_KEY],
    ids=[p.stem for p in EXAMPLES] + ["chain", "branches", "every key"],
)
def test_round_trip_of_every_example(doc):
    before = copy.deepcopy(doc)
    graph = Graph.from_document(doc, None, CATALOG)
    assert graph.to_document() == before
    assert doc == before
    # What comes back is a copy: changing it changes neither the graph nor the original.
    graph.to_document()["steps"][0]["id"] = "changed"
    assert graph.to_document() == doc == before


def test_a_document_out_of_canonical_form_comes_back_canonical():
    # Empty and default keys say nothing: the engine's own Workflow.to_dict drops them, and
    # so does the sidecar before the hub sees the document.
    doc = document(
        check("ngons", when=None, requires=[], settings={}), step("usd", after=None), dcc="*"
    )
    graph = Graph.from_document(doc, None, CATALOG)
    assert graph.to_document() == parse_workflow(doc)[0].to_dict()


def test_a_document_the_engine_rejects_raises():
    with pytest.raises(ValueError, match="kind must be one of"):
        opened(step("usd", "ingestor"))
    # The engine has a description on the workflow, not on a step.
    with pytest.raises(ValueError, match="unknown keys description"):
        opened(step("usd", description="The USD file"))
    with pytest.raises(ValueError, match="JSON object"):
        Graph.from_document([], None, CATALOG)
    # parse_workflow lets this through, but nodes and wires go by id.
    with pytest.raises(ValueError, match="'usd' is used twice"):
        opened(step("usd"), step("usd"))


def test_a_broken_graph_still_opens():
    # A cycle or a wait for a missing step is there to be repaired in the graph.
    doc = document(
        step("usd", after=["preview"], requires=["preview"]),
        step("preview", after=["usd"]),
        step("alembic", after=["gone", "usd"]),
    )
    graph = Graph.from_document(doc, None, CATALOG)
    assert set(graph.wires()) == {
        Wire("preview", "usd", "preview", True),
        Wire("usd", "preview", "", True),
        Wire("usd", "alembic", "", True),
    }
    assert graph.parents("alembic") == ("gone", "usd")
    assert graph.missing_inputs() == {}
    assert set(graph.to_layout()["positions"]) == {"usd", "preview", "alembic"}
    assert graph.to_document() == doc


def test_missing_inputs():
    assert opened(step("alembic"), step("preview", requires=["usd"])).missing_inputs() == {
        "preview": ("usd",)
    }
    assert opened(step("usd"), step("preview", requires=["usd"])).missing_inputs() == {}
    # A writer that is not upstream does not help.
    apart = opened(step("usd"), check("usd_check", after=[]))
    assert apart.missing_inputs() == {"usd_check": ("usd",)}


def test_an_unknown_step_upstream_may_write_what_is_missing():
    # As the engine's check: what a plugin nobody knows writes is not known either.
    need = step("preview", requires=["usd"])
    assert opened(step("studio_tool"), need).missing_inputs() == {}
    assert opened(step("studio_tool", produces=["cache"]), need).missing_inputs() == {
        "preview": ("usd",)
    }
    assert opened(check("studio_check"), need).missing_inputs() == {"preview": ("usd",)}


def test_automatic_layout_is_stable_and_left_to_right():
    graph = Graph.from_document(BRANCHES, None, CATALOG)
    layout = graph.to_layout()
    assert layout == Graph.from_document(BRANCHES, None, CATALOG).to_layout()

    positions = layout["positions"]
    assert set(positions) == {"usd", "alembic", "freeze", "usd_check"}  # no rows
    assert len({tuple(p) for p in positions.values()}) == 4
    assert all(x > 0 for x, _y in positions.values())  # clear of the box at the origin
    for node_id in ("usd", "alembic", "usd_check"):
        for parent in graph.parents(node_id):
            left = 0 if parent == BOX else positions[parent][0]
            assert positions[node_id][0] > left
    # Steps listed before the ones they wait for are still placed after them.
    turned = opened(step("alembic", after=["usd"]), step("usd", after=[]))
    positions = turned.to_layout()["positions"]
    assert positions["alembic"][0] > positions["usd"][0]


def test_given_positions_are_kept_and_the_rest_are_automatic():
    automatic = Graph.from_document(CHAIN, None, CATALOG).to_layout()["positions"]
    given = {"positions": {"usd": [900, -40.5], "gone": [1, 2], "alembic": ["bad"]}}
    graph = Graph.from_document(CHAIN, given, CATALOG)
    assert graph.node("usd").pos == (900, -40.5)
    assert graph.to_layout() == {
        "positions": {"usd": [900, -40.5], "alembic": automatic["alembic"]}
    }
    assert Graph.from_document(CHAIN, {"positions": None}, CATALOG).to_layout() == {
        "positions": automatic
    }
