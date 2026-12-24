"""The publish graph's model (TM5-199): a workflow document as nodes, rows and wires, and
back. Plain Python: no Qt fixture."""

from __future__ import annotations

import copy
import json
import random
from pathlib import Path

import pytest

from tik_manager5.workflows import parse_workflow, workflow_from_category
from tik_manager5.workflows.model import check_structure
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
CHAIN_OF_THREE = document(check("ngons"), step("usd"), step("alembic"))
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
    assert set(graph.to_layout()["positions"]) == {BOX, "usd", "preview", "alembic"}
    assert graph.to_document() == doc


def test_missing_inputs():
    assert opened(step("alembic"), step("preview", requires=["usd"])).missing_inputs() == {
        "preview": ("usd",)
    }
    assert opened(step("usd"), step("preview", requires=["usd"])).missing_inputs() == {}
    # A writer that is not upstream does not help.
    apart = opened(step("usd"), check("usd_check", after=[]))
    assert apart.missing_inputs() == {"usd_check": ("usd",)}


def test_a_step_without_a_kind_is_resolved_as_the_engine_does():
    # A validator or an extractor first; an action only when there is neither.
    shared = [*CATALOG, plugin("action", "usd"), plugin("action", "ngons")]
    doc = document({"id": "ngons", "plugin": "ngons"}, {"id": "usd", "plugin": "usd"})
    graph = Graph.from_document(doc, None, shared)
    assert [(n.kind, n.known) for n in graph.nodes] == [("validator", True), ("extractor", True)]
    assert ids(graph.rows) == ["ngons"]
    assert opened({"id": "freeze", "plugin": "freeze"}).node("freeze").kind == "action"
    said = Graph.from_document(document(step("usd", "action")), None, shared).node("usd")
    assert (said.kind, said.known) == ("action", True)
    # A validator and an extractor of one name: the engine cannot tell either.
    both = Graph.from_document(doc, None, [*shared, plugin("validator", "usd")]).node("usd")
    assert (both.kind, both.known) == ("", False)


def test_a_parent_named_twice_is_one_parent():
    doc = document(
        check("ngons"), step("usd", after=["ngons", "ngons"]), step("alembic", after=["usd", "usd"])
    )
    graph = Graph.from_document(doc, None, CATALOG)
    assert graph._parents == {"ngons": (), "usd": (BOX,), "alembic": ("usd",)}
    assert graph.wires() == [Wire(BOX, "usd", "", True), Wire("usd", "alembic", "", True)]
    assert graph.to_document() == doc  # not edited: still the file as it was
    graph.set_info(label="Model")
    assert graph.to_document() == {**CHAIN_OF_THREE, "label": "Model"}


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
    assert positions.pop(BOX) == [0, 0]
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
        "positions": {BOX: [0, 0], "usd": [900, -40.5], "alembic": automatic["alembic"]}
    }
    assert Graph.from_document(CHAIN, {"positions": None}, CATALOG).to_layout() == {
        "positions": automatic
    }


def test_the_box_has_a_place_in_the_layout():
    graph = Graph.from_document(CHAIN, None, CATALOG)
    assert graph.box_pos == (0.0, 0.0)
    assert graph.to_layout()["positions"][BOX] == [0.0, 0.0]
    graph.move(BOX, (-60, 25))
    assert graph.box_pos == (-60, 25)
    assert graph.layout_dirty and not graph.dirty and not graph.can_undo
    again = Graph.from_document(CHAIN, graph.to_layout(), CATALOG)
    assert again.box_pos == (-60, 25)
    assert again.to_layout() == graph.to_layout()
    assert not again.layout_dirty
    assert Graph.from_document(CHAIN, {"positions": {BOX: "bad"}}, CATALOG).box_pos == (0.0, 0.0)
    # A node without a place goes right of the box, wherever that is.
    graph = opened(check("ngons"), layout={"positions": {BOX: [900, 40]}})
    assert graph.node(graph.add("usd")).pos == (900 + 280, 40)


def test_the_catalog_entry_of_a_node():
    graph = Graph.from_document(EVERY_KEY, None, CATALOG)
    by_name = {(e["kind"], e["name"]): e for e in CATALOG}
    assert graph.entry("ngons") == by_name["validator", "ngons"]
    assert graph.entry("small") == by_name["extractor", "preview"]  # its step has no kind
    assert opened(check("misspeled")).entry("misspeled") is None
    # The kind the step says decides between two plugins of one name.
    shared = [plugin("action", "usd"), *CATALOG]
    graph = Graph.from_document(
        document(step("usd"), step("b", "action", plugin="usd")), {}, shared
    )
    assert (graph.entry("usd")["kind"], graph.entry("b")["kind"]) == ("extractor", "action")
    with pytest.raises(KeyError):
        graph.entry("gone")


def test_ancestors_are_every_step_upstream():
    graph = Graph.from_document(BRANCHES, None, CATALOG)
    assert graph.ancestors("usd_check") == {"usd", "alembic", "names", "ngons"}
    assert isinstance(graph.ancestors("usd_check"), frozenset)
    assert graph.ancestors("names") == {"ngons"}
    assert graph.ancestors("ngons") == graph.ancestors("freeze") == frozenset()
    # A cycle or a missing step does not stop it.
    broken = opened(step("usd", after=["preview"]), step("preview", after=["usd", "gone"]))
    assert broken.ancestors("usd") == {"preview"}
    with pytest.raises(KeyError):
        graph.ancestors("gone")


# -- editing ---------------------------------------------------------------------------


def text(value):
    return json.dumps(value, sort_keys=True)


def written(graph):
    """Step id -> its ``after`` in the document, or None, in the document's order."""
    return {s["id"]: s.get("after") for s in graph.to_document()["steps"]}


def edges(graph):
    """The written document's edges, once the engine has read it without a problem."""
    workflow, problems = parse_workflow(graph.to_document())
    assert problems == []
    assert check_structure(workflow) == []
    return {step_id: set(parents) for step_id, parents in workflow.edges().items()}


def state(graph):
    """Everything undo must bring back."""
    return copy.deepcopy(
        (
            text(graph.to_document()),
            graph.to_layout(),
            graph.nodes,
            graph.wires(),
            {n.id: graph.parents(n.id) for n in graph.nodes},
            graph.dirty,
            graph.layout_dirty,
        )
    )


def test_build_the_usd_example_from_nothing():
    catalog = [
        plugin("validator", "ngons"),
        plugin("validator", "names"),
        plugin("extractor", "source", produces=["source"]),
        plugin("extractor", "usd", produces=["usd"]),
        plugin("validator", "usd_check", target="package", on=False, requires=["usd"]),
        plugin("extractor", "preview", produces=["preview"]),
    ]
    definition = {"validations": ["ngons", "names"], "extracts": ["source", "usd"]}
    start = workflow_from_category("model", "Model", definition, catalog)
    graph = Graph.from_document(start.to_dict(), None, catalog)

    usd_check = graph.add("usd_check")
    graph.connect("usd", usd_check)
    preview = graph.add("preview")
    graph.set_needs(preview, ["usd"])
    graph.connect("usd", preview)
    graph.set_condition(
        preview, {"source": "metadata", "key": "stage", "op": "not_equals", "value": "blocking"}
    )

    assert edges(graph) == {
        "ngons": set(),
        "names": {"ngons"},
        "source": {"names"},
        "usd": {"source"},
        "usd_check": {"usd"},
        "preview": {"usd"},
    }
    assert set(graph.wires()) == {
        Wire(BOX, "source", "", True),
        Wire("source", "usd", "", True),
        Wire("usd", "usd_check", "usd", True),
        Wire("usd", "preview", "usd", True),
    }
    assert graph.missing_inputs() == {}
    last = {s["id"]: s for s in graph.to_document()["steps"]}["preview"]
    assert last["when"] == {"metadata": "stage", "not_equals": "blocking"}
    assert last["requires"] == ["usd"]


def test_add_a_scene_validator_as_a_row_or_a_node():
    graph = Graph.from_document(CHAIN, None, CATALOG)
    assert graph.add("scale") == "scale"
    assert ids(graph.rows) == ["ngons", "names", "scale"]
    assert graph.add("names", row=0) == "names-2"
    assert ids(graph.rows) == ["names-2", "ngons", "names", "scale"]
    assert graph.parents("usd") == (BOX,)
    assert edges(graph)["usd"] == {"scale"}

    apart = graph.add("scale", pos=(500, 600))
    assert ids(graph.rows) == ["names-2", "ngons", "names", "scale"]
    assert not graph.node(apart).row
    assert graph.node(apart).pos == (500, 600)
    assert graph.parents(apart) == ()
    assert edges(graph)[apart] == set()
    with pytest.raises(ValueError, match="pos or row"):
        graph.add("scale", pos=(0, 0), row=0)


def test_add_any_other_plugin():
    graph = Graph.from_document(CHAIN, None, CATALOG)
    before = state(graph)
    for name in ("usd", "usd_check", "freeze"):
        with pytest.raises(ValueError, match="scene checks box"):
            graph.add(name, row=0)
    with pytest.raises(KeyError, match="misspeled"):
        graph.add("misspeled")
    assert state(graph) == before
    assert not graph.can_undo

    new = graph.node(graph.add("usd_check"))
    assert (new.id, new.plugin, new.kind, new.target) == (
        "usd_check",
        "usd_check",
        "validator",
        "package",
    )
    assert (new.label, new.inputs, new.outputs) == ("Usd Check", ("usd",), ())
    assert new.takes_files and new.known and not new.row
    assert new.dccs == ("maya",)
    assert graph.parents("usd_check") == ()
    assert not any("usd_check" in (w.source, w.target) for w in graph.wires())
    assert new.pos not in [n.pos for n in graph.nodes if n.id != "usd_check" and not n.row]
    assert check("usd_check", after=[]) in graph.to_document()["steps"]
    assert graph.node(graph.add("freeze")).kind == "action"


def test_add_to_an_empty_workflow():
    graph = opened()
    graph.add("usd", pos=(0, 0))
    assert graph.to_document() == document(step("usd"))
    graph.add("ngons")
    assert graph.to_document() == document(check("ngons"), step("usd", after=[]))


def test_add_does_not_take_an_id_a_step_already_waits_for():
    # Else the new node would have a child at once.
    graph = opened(step("alembic", after=["usd"]))
    assert graph.add("usd") == "usd-2"
    assert graph.wires() == []
    # The wait for the missing step can be removed.
    graph.disconnect("usd", "alembic")
    assert edges(graph) == {"alembic": set(), "usd-2": set()}


def test_add_a_name_two_kinds_share():
    graph = Graph.from_document(document(), None, [*CATALOG, plugin("action", "usd")])
    assert graph.node(graph.add("usd")).kind == "extractor"
    graph = Graph.from_document(document(), None, [*CATALOG, plugin("validator", "usd")])
    with pytest.raises(ValueError, match="both a validator and an extractor"):
        graph.add("usd")


def test_add_says_which_kind():
    shared = [
        *CATALOG,
        plugin("action", "usd"),
        plugin("validator", "usd"),
        plugin("action", "ngons"),
    ]
    graph = Graph.from_document(document(), None, shared)
    ids_by_kind = {k: graph.add("usd", kind=k) for k in ("action", "validator", "extractor")}
    for kind, node_id in ids_by_kind.items():
        assert graph.node(node_id).kind == kind
        assert graph.node(node_id).known
    assert ids(graph.rows) == [ids_by_kind["validator"]]
    assert not graph.node(graph.add("ngons", kind="action")).row
    kinds = [(s["plugin"], s["kind"]) for s in graph.to_document()["steps"]]
    assert sorted(kinds) == [
        ("ngons", "action"),
        ("usd", "action"),
        ("usd", "extractor"),
        ("usd", "validator"),
    ]
    before = state(graph)
    for name, kind in (("alembic", "validator"), ("misspeled", "action"), ("usd", "hook")):
        with pytest.raises(KeyError, match=name):
            graph.add(name, kind=kind)
    assert state(graph) == before


@pytest.mark.parametrize(
    "source, target, why",
    [
        ("usd", "usd", "itself"),
        (BOX, BOX, "scene checks box"),
        ("usd", BOX, "scene checks box"),
        ("usd", "names", "scene checks box"),
        (BOX, "names", "scene checks box"),
        ("names", "alembic", "scene checks box"),  # a wire leaves the box as a whole
        ("alembic", "usd", "already runs after"),  # a direct and an indirect cycle
        ("preview", "usd", "already runs after"),
        ("usd", "alembic", "already"),
        (BOX, "usd", "already"),
    ],
)
def test_refused_wires(source, target, why):
    graph = opened(check("ngons"), check("names"), step("usd"), step("alembic"), step("preview"))
    before = state(graph)
    reason = graph.can_connect(source, target)
    assert why in reason
    with pytest.raises(ValueError) as caught:
        graph.connect(source, target)
    assert str(caught.value) == reason
    assert state(graph) == before
    assert not graph.can_undo


def test_connect_and_disconnect():
    graph = opened(check("ngons"), step("usd"), step("alembic"), step("preview", requires=["usd"]))
    assert Wire("usd", "preview", "usd", False) in graph.wires()
    assert graph.can_connect("usd", "preview") == ""
    graph.connect("usd", "preview")
    assert graph.parents("preview") == ("alembic", "usd")
    assert Wire("usd", "preview", "usd", True) in graph.wires()
    graph.disconnect("alembic", "preview")
    assert edges(graph)["preview"] == {"usd"}
    graph.connect(BOX, "preview")
    assert edges(graph)["preview"] == {"usd", "ngons"}
    graph.disconnect(BOX, "preview")
    graph.disconnect("usd", "preview")
    assert edges(graph)["preview"] == set()
    assert graph.missing_inputs() == {"preview": ("usd",)}
    with pytest.raises(ValueError, match="no wire"):
        graph.disconnect("usd", "preview")
    with pytest.raises(KeyError):
        graph.connect("gone", "usd")


def test_remove_drops_wires_and_children_do_not_inherit():
    graph = opened(check("ngons"), step("usd"), step("alembic"), step("preview"))
    graph.remove(["alembic"])
    assert graph.parents("preview") == ()
    assert edges(graph) == {"ngons": set(), "usd": {"ngons"}, "preview": set()}
    graph.remove(["usd", "preview"])
    assert ids(graph.nodes) == ["ngons"]
    before = state(graph)
    with pytest.raises(KeyError):
        graph.remove(["ngons", "gone"])
    assert state(graph) == before


def test_removing_the_last_row_rewires_the_box():
    graph = opened(
        check("ngons"),
        check("names"),
        check("scale"),
        step("usd"),
        step("alembic", after=["scale"]),
        step("preview", after=["scale", "usd"]),
    )
    graph.remove(["scale"])
    assert edges(graph) == {
        "ngons": set(),
        "names": {"ngons"},
        "usd": {"names"},
        "alembic": {"names"},
        "preview": {"names", "usd"},
    }
    graph.remove(["ngons", "names"])
    assert graph.rows == []
    assert edges(graph) == {"usd": set(), "alembic": set(), "preview": {"usd"}}
    # The wires are still on the box: a check put back in it runs before them again.
    graph.add("names")
    assert edges(graph)["usd"] == edges(graph)["alembic"] == {"names"}


def test_move_a_row():
    graph = opened(check("ngons"), check("names"), check("scale"), step("usd"))
    graph.move_row("scale", 0)
    assert ids(graph.rows) == ["scale", "ngons", "names"]
    assert graph.parents("scale") == ()
    assert graph.parents("ngons") == ("scale",)
    assert graph.to_document()["steps"] == [
        check("scale"),
        check("ngons"),
        check("names"),
        step("usd"),
    ]
    graph.move_row("scale", 1)
    assert ids(graph.rows) == ["ngons", "scale", "names"]
    graph.move_row("ngons", 9)
    assert ids(graph.rows) == ["scale", "names", "ngons"]
    with pytest.raises(ValueError, match="scene checks box"):
        graph.move_row("usd", 0)


def test_a_node_goes_into_the_box_and_a_row_comes_out():
    graph = opened(check("ngons"), step("usd"), check("names"), step("alembic"))
    graph.to_box("names", 0)
    assert ids(graph.rows) == ["names", "ngons"]
    # What waited for the check now waits for the box; the check no longer waits for usd.
    assert edges(graph) == {
        "names": set(),
        "ngons": {"names"},
        "usd": {"ngons"},
        "alembic": {"ngons"},
    }
    graph.from_box("ngons", (10, 20))
    assert ids(graph.rows) == ["names"]
    assert graph.node("ngons").pos == (10, 20)
    assert graph.parents("ngons") == ()
    assert edges(graph) == {
        "names": set(),
        "ngons": set(),
        "usd": {"names"},
        "alembic": {"names"},
    }
    with pytest.raises(ValueError, match="scene checks box"):
        graph.from_box("usd", (0, 0))
    with pytest.raises(ValueError, match="already"):
        graph.to_box("names", 0)
    for node_id in ("usd", graph.add("sizes")):
        with pytest.raises(ValueError, match="scene checks box"):
            graph.to_box(node_id, 0)


def test_set_needs_settings_and_info():
    graph = Graph.from_document(CHAIN, None, CATALOG)
    graph.add("usd_check")
    graph.set_needs("usd_check", ["alembic", "usd", "alembic"])
    assert graph.node("usd_check").needs == ("alembic", "usd")
    assert graph.node("usd_check").inputs == ("usd", "alembic")
    graph.set_needs("usd_check", [])
    assert graph.node("usd_check").inputs == ("usd",)

    settings = {"frames": {"start": 1}}
    graph.set_settings("usd", settings)
    settings["frames"]["start"] = 2
    assert graph.node("usd").settings == {"frames": {"start": 1}}
    graph.set_settings("usd", {})
    assert "settings" not in graph.to_document()["steps"][2]

    graph.set_info(label="Model", description="For film.")
    graph.set_info(description="")
    assert graph.to_document()["label"] == "Model"
    assert "description" not in graph.to_document()


@pytest.mark.parametrize("roles", ["usd", [""], [5], ["usd", None], None, {"usd": 1}])
def test_needs_the_engine_would_not_read_are_refused(roles):
    graph = Graph.from_document(CHAIN, None, CATALOG)
    graph.set_needs("alembic", ["usd"])
    before = state(graph)
    with pytest.raises(ValueError, match="needs"):
        graph.set_needs("alembic", roles)
    assert state(graph) == before


@pytest.mark.parametrize("key", ["label", "description"])
def test_info_the_engine_would_not_read_is_refused(key):
    graph = Graph.from_document(CHAIN, None, CATALOG)
    before = state(graph)
    for value in (5, ["Model"], False):
        with pytest.raises(ValueError, match=key):
            graph.set_info(**{key: value})
    assert state(graph) == before
    assert not graph.can_undo


def test_an_edit_that_raises_changes_nothing():
    graph = Graph.from_document(CHAIN, None, CATALOG)
    before = state(graph)
    with pytest.raises(ValueError):
        graph.from_box("names", (1,))
    with pytest.raises(ValueError):
        graph.add("usd", pos=(1, 2, 3))
    with pytest.raises(ValueError):
        graph.move(BOX, (1,))
    assert state(graph) == before
    assert not graph.can_undo
    assert graph.add("preview") == "preview"
    assert edges(graph)["preview"] == set()


def test_set_condition_stores_what_the_file_holds():
    graph = Graph.from_document(CHAIN, None, CATALOG)
    graph.set_condition(
        "names", {"source": "context", "key": "dcc", "op": "equals", "value": "maya"}
    )
    assert graph.node("names").condition == {"context": "dcc", "equals": "maya"}
    # Read back in the shape it was given.
    assert graph.condition("names") == {
        "source": "context",
        "key": "dcc",
        "op": "equals",
        "value": "maya",
    }
    small = Graph.from_document(EVERY_KEY, None, CATALOG)
    stored = small.condition("small")
    assert stored == {"source": "metadata", "key": "stage", "op": "not_equals", "value": "blocking"}
    small.set_condition("small", stored)
    assert not small.can_undo
    assert graph.condition("usd") is None
    with pytest.raises(KeyError):
        graph.condition("gone")
    assert graph.to_document()["steps"][1]["when"] == {"context": "dcc", "equals": "maya"}
    edges(graph)
    before = state(graph)
    for bad in (
        {"source": "context", "key": "shot", "op": "equals", "value": 1},
        {"source": "metadata", "key": "", "op": "equals", "value": 1},
        {"source": "metadata", "key": "stage", "op": "equals", "value": [1]},
        {"source": "metadata", "key": "stage"},
    ):
        with pytest.raises(ValueError, match="when|condition"):
            graph.set_condition("names", bad)
    assert state(graph) == before
    graph.set_condition("names", None)
    assert graph.node("names").condition is None
    assert graph.to_document() == CHAIN


def test_steps_with_no_order_between_them_are_written_as_opened_then_as_added():
    layout = {"positions": {"usd": [300, 50], "alembic": [300, 0]}}
    graph = opened(check("ngons"), step("usd"), step("alembic", after=[]), layout=layout)
    graph.add("preview", pos=(100, 90))
    graph.add("freeze", pos=(-300, 0))
    listed = ["ngons", "usd", "alembic", "preview", "freeze"]
    assert list(written(graph)) == listed
    # Positions never decide it.
    graph.move("freeze", (0, -900))
    graph.tidy()
    graph.set_info(label="Model")
    assert list(written(graph)) == listed
    # Parents first; `after` only where it differs from the step before.
    graph.connect("preview", "usd")
    graph.connect(BOX, "alembic")
    assert written(graph) == {
        "ngons": None,
        "alembic": None,
        "preview": [],
        "usd": ["ngons", "preview"],
        "freeze": [],
    }
    # Without the wire the file's order holds again.
    graph.disconnect("preview", "usd")
    assert list(written(graph)) == listed
    # A plugin removed and added again is a new step: last.
    graph.remove(["usd"])
    assert graph.add("usd") == "usd"
    assert list(written(graph)) == ["ngons", "alembic", "preview", "freeze", "usd"]
    graph.undo()
    graph.undo()
    assert list(written(graph)) == listed


def test_the_first_edit_keeps_the_order_a_hand_written_file_runs_in():
    # freeze starts a branch of its own: the automatic layout puts it in the first column.
    doc = document(step("usd"), step("alembic"), step("freeze", "action", after=[]))
    graph = Graph.from_document(doc, None, CATALOG)
    graph.set_info(label="Model")
    assert graph.to_document() == {**doc, "label": "Model"}
    # Also when a step is listed before one it waits for: as the engine runs it.
    doc = document(
        step("usd", after=["preview"]), step("alembic", after=[]), step("preview", after=[])
    )
    ran = [s.id for s in parse_workflow(doc)[0].order()]
    graph = Graph.from_document(doc, None, CATALOG)
    graph.set_info(label="Model")
    assert list(written(graph)) == ran == ["alembic", "preview", "usd"]


def test_an_edit_writes_after_only_where_it_says_something():
    graph = Graph.from_document(BRANCHES, None, CATALOG)
    graph.set_info(label="Model")
    assert written(graph) == {
        "ngons": None,
        "names": None,
        "usd": None,
        "alembic": ["names"],
        "freeze": [],
        "usd_check": ["usd", "alembic"],
    }


def test_a_broken_graph_is_edited_and_repaired():
    graph = opened(
        step("usd", after=["preview"]),
        step("preview", after=["usd"]),
        step("alembic", after=["gone", "usd"]),
    )
    graph.set_info(label="Model")
    assert parse_workflow(graph.to_document())[0].edges() == {
        "usd": ("preview",),
        "preview": ("usd",),
        "alembic": ("gone", "usd"),
    }
    graph.disconnect("preview", "usd")
    graph.disconnect("gone", "alembic")
    assert edges(graph) == {"usd": set(), "preview": {"usd"}, "alembic": {"usd"}}


@pytest.mark.parametrize("doc", [CHAIN, BRANCHES, EVERY_KEY], ids=["chain", "branches", "every"])
def test_an_unedited_graph_writes_the_opened_document(doc):
    graph = Graph.from_document(doc, None, CATALOG)
    assert text(graph.to_document()) == text(doc)
    assert not graph.dirty and not graph.layout_dirty
    # Moving nodes, or setting what is set already, is no edit of the document.
    graph.move("usd", (-900, 900))
    graph.tidy()
    node = graph.node("usd")
    graph.set_settings("usd", node.settings)
    graph.set_needs("usd", node.needs)
    graph.set_info(label=graph.label)
    graph.move_row("ngons", 0)
    graph.remove([])
    assert text(graph.to_document()) == text(doc)
    assert not graph.dirty
    # An edit taken back gives the file as it was, not as the editor would write it.
    graph.add("alembic")
    assert graph.dirty
    assert graph.undo()
    assert text(graph.to_document()) == text(doc)
    assert not graph.dirty


def test_undo_redo_walks_every_edit():
    graph = Graph.from_document(BRANCHES, None, CATALOG)
    edits = [
        lambda: graph.add("scale"),
        lambda: graph.add("preview", pos=(700, 10)),
        lambda: graph.connect("usd", "preview"),
        lambda: graph.set_needs("preview", ["usd"]),
        lambda: graph.set_condition(
            "preview", {"source": "metadata", "key": "hero", "op": "equals", "value": True}
        ),
        lambda: graph.set_settings("usd", {"up": "y"}),
        lambda: graph.move_row("scale", 0),
        lambda: graph.from_box("names", (5, 5)),
        lambda: graph.disconnect(BOX, "alembic"),
        lambda: graph.remove(["usd", "ngons"]),
        lambda: graph.to_box("names", 0),
        lambda: graph.set_info(label="Model"),
    ]
    states = [state(graph)]
    for edit in edits:
        edit()
        states.append(state(graph))
    assert len({text([s[0], s[1]]) for s in states}) == len(states)

    for expected in reversed(states[:-1]):
        assert graph.can_undo and graph.undo()
        assert state(graph) == expected
    assert not graph.can_undo and not graph.undo()
    for expected in states[1:]:
        assert graph.can_redo and graph.redo()
        assert state(graph) == expected
    assert not graph.can_redo and not graph.redo()


def test_undo_and_redo_leave_the_nodes_where_they_are():
    graph = Graph.from_document(CHAIN, None, CATALOG)
    preview = graph.add("preview", pos=(700, 10))
    graph.move("usd", (1, 2))
    graph.move("alembic", (3, 4))
    graph.move(BOX, (5, 6))
    graph.move(preview, (7, 8))
    graph.undo()
    assert graph.to_layout() == {"positions": {BOX: [5, 6], "usd": [1, 2], "alembic": [3, 4]}}
    graph.move("usd", (10, 20))
    graph.redo()
    # The node that comes back is where it was when it went.
    assert [graph.node(i).pos for i in ("usd", "alembic", preview)] == [(10, 20), (3, 4), (7, 8)]
    assert graph.box_pos == (5, 6)


def test_a_removed_node_comes_back_where_it_was():
    graph = Graph.from_document(CHAIN, None, CATALOG)
    graph.set_info(label="Model")
    graph.move("usd", (1, 2))
    graph.remove(["usd"])
    # Another node takes its id meanwhile, somewhere else.
    assert graph.add("usd", pos=(500, 500)) == "usd"
    graph.undo()
    graph.undo()
    assert graph.node("usd").pos == (1, 2)
    graph.move("usd", (3, 4))
    graph.undo()  # the label
    assert graph.node("usd").pos == (3, 4)
    assert graph.redo() and graph.redo() and graph.redo()
    assert graph.node("usd").pos == (500, 500)
    # A check that leaves the box, or goes in: its place on the canvas, not the row's.
    graph.from_box("names", (50, 60))
    graph.move("names", (70, 80))
    graph.to_box("names", 0)
    graph.undo()
    assert graph.node("names").pos == (70, 80)
    graph.undo()
    assert graph.node("names").row
    graph.redo()
    assert graph.node("names").pos == (70, 80)


def test_a_new_edit_clears_redo():
    graph = Graph.from_document(CHAIN, None, CATALOG)
    graph.add("scale")
    graph.undo()
    graph.move("usd", (1, 2))  # not an edit
    assert graph.can_redo
    graph.set_info(label="Model")
    assert not graph.can_redo


def test_true_and_one_are_different_values():
    # Python says True == 1; the file and the engine do not.
    graph = Graph.from_document(CHAIN, None, CATALOG)
    graph.set_settings("usd", {"triangulate": 1})
    graph.mark_saved(4)
    graph.set_settings("usd", {"triangulate": True})
    assert graph.node("usd").settings["triangulate"] is True
    assert graph.dirty and graph.can_undo


def test_move_changes_the_layout_only():
    graph = Graph.from_document(CHAIN, None, CATALOG)
    graph.add("preview", pos=(300, 500))
    graph.add("freeze", pos=(300, 600))
    graph.mark_saved(4)
    before = graph.to_document()
    graph.move("freeze", (300, 0))
    assert graph.to_document() == before
    assert graph.layout_dirty and not graph.dirty
    assert graph.to_layout()["positions"]["freeze"] == [300, 0]
    graph.mark_saved(4)
    assert not graph.layout_dirty
    with pytest.raises(ValueError, match="scene checks box"):
        graph.move("ngons", (0, 0))


def test_tidy_lays_out_every_node_and_is_no_edit():
    layout = {"positions": {BOX: [40, 40], "usd": [900, 900], "alembic": [-5, 3]}}
    graph = Graph.from_document(CHAIN, layout, CATALOG)
    graph.add("preview")
    graph.undo()
    graph.tidy()
    assert graph.to_layout() == Graph.from_document(CHAIN, None, CATALOG).to_layout()
    assert graph.layout_dirty and not graph.dirty
    assert not graph.can_undo and graph.can_redo


def test_mark_saved_makes_the_current_state_the_clean_one():
    graph = Graph.from_document(CHAIN, None, CATALOG)
    graph.add("preview")
    assert graph.dirty and graph.layout_dirty
    graph.mark_saved(4)
    assert graph.version == graph.to_document()["version"] == 4
    assert not graph.dirty and not graph.layout_dirty
    graph.undo()
    assert graph.version == 4  # the file's version is not part of the edit
    assert graph.dirty and graph.layout_dirty
    graph.redo()
    assert not graph.dirty and not graph.layout_dirty


def test_mark_saved_marks_what_was_sent():
    graph = Graph.from_document(CHAIN, None, CATALOG)
    graph.add("preview")
    sent, sent_layout = graph.to_document(), graph.to_layout()
    # While it is being saved:
    graph.set_info(label="Model")
    graph.move("usd", (1, 2))
    graph.mark_saved(4, sent, sent_layout)
    assert graph.version == 4
    assert graph.dirty and graph.layout_dirty
    graph.undo()
    assert not graph.dirty and graph.layout_dirty
    # The answer of workflows.save has the new version in its document.
    graph.set_info(label="Model")
    sent = graph.to_document()
    graph.mark_saved(5, document={**sent, "version": 5})
    assert not graph.dirty and not graph.layout_dirty  # the layout is the live one
    graph.move("usd", (3, 4))
    graph.mark_saved(5, layout=sent_layout)
    assert not graph.dirty and graph.layout_dirty


def test_a_lone_check_right_after_the_box_reopens_as_its_last_row():
    # The file has no box, only steps: a scene validator that alone waits for the last row
    # is what one more row looks like. It runs the same.
    graph = opened(check("ngons"))
    graph.add("names", pos=(100, -100))
    graph.add("usd")
    graph.connect(BOX, "names")
    assert not graph.node("names").row
    again = Graph.from_document(graph.to_document(), graph.to_layout(), CATALOG)
    assert ids(again.rows) == ["ngons", "names"]
    assert edges(again) == edges(graph) == {"ngons": set(), "names": {"ngons"}, "usd": set()}
    # With another step waiting for the box, the check stays a node.
    graph.connect(BOX, "usd")
    again = Graph.from_document(graph.to_document(), graph.to_layout(), CATALOG)
    assert ids(again.rows) == ["ngons"]


def test_the_file_always_says_what_the_graph_shows():
    """Random edits: the written edges are the graph's own, and the steps are listed as the
    engine runs them."""
    rng = random.Random(199)
    for _ in range(30):
        graph = Graph.from_document(rng.choice([CHAIN, BRANCHES, EVERY_KEY]), None, CATALOG)
        for _ in range(25):
            all_ids = [n.id for n in graph.nodes]
            row_ids = [n.id for n in graph.rows]
            pos = (rng.randrange(5) * 100, rng.randrange(5) * 100)
            action = rng.randrange(12)
            if action == 0:
                name = rng.choice(CATALOG)["name"]
                graph.add(name, pos=rng.choice([None, pos]))
            elif action == 1 and len(all_ids) > 3:
                graph.remove(rng.sample(all_ids, 2))
            elif action in (2, 3) and all_ids:
                source, target = rng.choice([BOX, *all_ids]), rng.choice(all_ids)
                if not graph.can_connect(source, target):
                    graph.connect(source, target)
            elif action == 4 and graph.wires():
                wire = rng.choice(graph.wires())
                if wire.direct:
                    graph.disconnect(wire.source, wire.target)
            elif action == 5 and row_ids:
                graph.from_box(rng.choice(row_ids), pos)
            elif action == 6:
                checks = [n.id for n in graph.nodes if n.target == "scene" and not n.row]
                if checks:
                    graph.to_box(rng.choice(checks), rng.randrange(3))
            elif action == 7 and row_ids:
                graph.move_row(rng.choice(row_ids), rng.randrange(3))
            elif action == 8 and all_ids:
                graph.set_needs(rng.choice(all_ids), rng.sample(["usd", "alembic", "x"], 2))
            elif action == 9:
                graph.undo()
            elif action == 10:
                graph.redo()
            elif action == 11 and all_ids:
                node_id = rng.choice([n for n in [BOX, *all_ids] if n not in row_ids])
                before = graph.to_document()
                graph.move(node_id, pos)
                assert graph.to_document() == before
            last = {graph.rows[-1].id} if graph.rows else set()
            shown = {
                n.id: set().union(*(last if p == BOX else {p} for p in graph.parents(n.id)))
                for n in graph.nodes
            }
            assert edges(graph) == shown
            workflow = parse_workflow(graph.to_document())[0]
            assert [s.id for s in workflow.order()] == ids(graph.nodes)
            assert ids(graph.nodes)[: len(graph.rows)] == ids(graph.rows)
            again = Graph.from_document(graph.to_document(), graph.to_layout(), CATALOG)
            assert again.to_document() == graph.to_document()
            again.set_info(label="Reopened")
            assert edges(again) == shown
            assert ids(again.nodes) == ids(graph.nodes)
        while graph.undo():
            pass
        assert not graph.dirty
