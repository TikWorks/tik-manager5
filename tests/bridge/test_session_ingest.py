"""Import and Reference through ingestor plugins: the element, the ingestor, the source
category and the stamp (TM5-111)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tik_bridge.session import Session
from tik_manager5.plugins import (
    Extractor,
    Ingestor,
    PluginFailure,
    PluginRegistry,
    rank_ingestors,
)
from tik_manager5.workflows import WorkflowRunner

SEEN: list = []


class Source(Extractor):
    name = "source"
    dcc = "maya"
    role = "source"

    def extract(self, output_dir, context):
        path = Path(output_dir) / "hero.ma"
        path.write_text("scene")
        return [self.element(path, role="source")]


class Alembic(Extractor):
    name = "alembic"
    dcc = "maya"
    role = "alembic"

    def extract(self, output_dir, context):
        path = Path(output_dir) / "hero.abc"
        path.write_text("abc")
        return [self.element(path, role="alembic")]


class IngestAlembic(Ingestor):
    """Bring an Alembic in, the way the publishing category wants it."""

    name = "alembic"
    label = "Ingest Alembic"
    dcc = "maya"
    roles = ("alembic",)
    extensions = (".abc",)
    modes = ("import", "reference")

    def ingest(self, request, context):
        SEEN.append((self.name, request.mode, request.role, context.category, request.path.name))
        SEEN.append(("metadata", dict(context.metadata), dict(context.source_metadata)))
        context.dcc.write_input_stamp("hero_abc", request.publish_version_id, request.number)
        return self.stamp(request)


class AnyFile(Ingestor):
    name = "any_file"
    label = "Import Any File"
    dcc = "maya"
    modes = ("import",)

    def ingest(self, request, context):
        SEEN.append((self.name, request.mode, request.role, context.category, request.path.name))
        context.dcc.write_input_stamp("any", request.publish_version_id, request.number)
        return self.stamp(request)


class Broken(Ingestor):
    name = "broken"
    label = "Broken"
    dcc = "maya"
    extensions = (".abc",)

    def ingest(self, request, context):
        raise PluginFailure("The cache is empty.")


@pytest.fixture
def published(project, handler):
    """Model publishes hero (source + alembic); a fresh animation scene is open."""
    SEEN.clear()
    registry = PluginRegistry()
    for plugin in (Source, Alembic, IngestAlembic, AnyFile, Broken):
        registry.register(plugin)
    runner = WorkflowRunner(registry, "maya", dcc_handler=handler)
    session = Session(project["engine"], handler, runner=runner)
    engine = project["engine"]
    model_task = engine.create_task(project["shot"].id, "model", ["Model"])
    (model,) = engine.children(model_task.id, "category")
    engine.set_setting("categories", "Model", {"type": "asset"})
    assert session.new_work(model.id, "hero", "model").ok
    result = session.publish("hero model")
    assert result.ok, (result.message, result.details)
    assert session.new_work(project["category"].id, "main", "anim").ok
    return session, result.publish_version


def test_reference_goes_through_the_best_ingestor_with_the_source_category(published, handler):
    session, pv = published
    result = session.ingest(pv.id, "reference", element="alembic")
    assert result.ok, result.message
    assert SEEN[0] == ("alembic", "reference", "alembic", "Model", "hero.abc")
    assert result.ingested["ingestor"] == "alembic"
    assert "with Ingest Alembic" in result.message
    assert handler.stamps["hero_abc"] == (pv.id, 1)
    # The animator's next work version knows it uses the model.
    saved = session.increment_version("with the model")
    assert pv.id in saved.work_version.body["inputs"]


def test_the_artist_can_pick_another_ingestor(published):
    session, pv = published
    result = session.ingest(pv.id, "import", element="alembic", ingestor="any_file")
    assert result.ok, result.message
    assert SEEN[0][0] == "any_file"


def test_an_ingestor_that_cannot_take_the_element_says_so(published):
    session, pv = published
    result = session.ingest(pv.id, "reference", element="alembic", ingestor="any_file")
    assert not result.ok and "any_file cannot reference" in result.message


def test_a_failing_ingestor_is_a_clear_failure(published):
    session, pv = published
    result = session.ingest(pv.id, "import", element="alembic", ingestor="broken")
    assert not result.ok and result.message == "The cache is empty."


def test_the_entry_element_by_default_and_unknown_elements(published):
    session, pv = published
    result = session.ingest(pv.id, "import")
    assert result.ok, result.message
    assert SEEN[0][2] in ("source", "alembic")
    missing = session.ingest(pv.id, "import", element="usd")
    assert not missing.ok and "no usd element" in missing.message


def test_ingestors_lists_what_is_loaded(published):
    session, _pv = published
    names = [e["name"] for e in session.ingestors()]
    assert names == ["alembic", "any_file", "broken"]
    alembic = session.ingestors()[0]
    assert alembic["description"].startswith("Bring an Alembic in, the way the publishing")


def test_rank_ingestors_role_then_extension_then_any():
    entries = [
        {"name": "any", "modes": ["import"]},
        {"name": "ext", "extensions": [".ABC"], "modes": ["import"]},
        {"name": "role", "roles": ["alembic"], "modes": ["import", "reference"]},
        {"name": "usd", "roles": ["usd"], "modes": ["import"]},
    ]
    ranked = rank_ingestors(entries, "alembic", "C:\\pub\\hero.abc")
    assert [(e["name"], e["match"]) for e in ranked] == [
        ("role", "role"),
        ("ext", "extension"),
        ("any", "any"),
    ]
    assert [e["name"] for e in rank_ingestors(entries, "alembic", "x.abc", "reference")] == ["role"]
    assert [e["name"] for e in rank_ingestors(entries, "preview", "x.jpg")] == ["any"]
