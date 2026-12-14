from __future__ import annotations

import warnings
from pathlib import Path

import pytest

from tik_manager5.plugins import (
    ExtractedElement,
    Extractor,
    FilesystemTransport,
    Ingestor,
    IngestRequest,
    InputStamp,
    PluginFailure,
    PluginRegistry,
    PublishRunner,
    Setting,
    SettingsWarning,
    ValidationResult,
    ValidationState,
    Validator,
    run_ingest,
)

CALLS: list[str] = []
PUBLISH_VERSION_ID = "0192f0c1-7a5e-7c2b-9d3e-4f5a6b7c8d9e"


class Passes(Validator):
    dcc = "maya"

    def check(self, context):
        CALLS.append("passes")
        return ValidationResult.ok()


class Fails(Validator):
    ignorable = False

    def check(self, context):
        CALLS.append("fails")
        return ValidationResult.failed("Two meshes have ngons.", items=["a", "b"])


class Warns(Validator):
    def check(self, context):
        CALLS.append("warns")
        return ValidationResult.warning("Scene units are cm.")


class Crashes(Validator):
    def check(self, context):
        CALLS.append("crashes")
        raise RuntimeError("boom")


class Fixable(Validator):
    def __init__(self):
        self.broken = True

    def check(self, context):
        CALLS.append("fixable")
        if self.broken:
            return ValidationResult.failed("Pivots off.", items=["pCube1"])
        return ValidationResult.ok()

    def fix(self, context, result):
        self.broken = False
        return self.check(context)

    def select(self, context, result):
        CALLS.append(f"select:{','.join(result.items)}")


class Houdini(Validator):
    dcc = "houdini"

    def check(self, context):
        CALLS.append("houdini")
        return ValidationResult.ok()


class Optional(Validator):
    enabled_by_default = False

    def check(self, context):
        CALLS.append("optional")
        return ValidationResult.ok()


class PackageHasAbc(Validator):
    target = "package"

    def check(self, context):
        CALLS.append("package")
        roles = [e.role for e in context.elements]
        if "cache" not in roles:
            return ValidationResult.failed("No cache in the package.")
        return ValidationResult.ok()


class Cache(Extractor):
    role = "cache"
    extensions = (".abc",)
    settings = {"frames": Setting(10, type="int"), "format": "ogawa"}

    def extract(self, output_dir, context):
        CALLS.append("cache")
        path = output_dir / f"{context.name}_v{context.publish_version:03d}.abc"
        path.write_text(f"{context.settings['frames']} {context.settings['format']}")
        return [self.element(path)]


class Source(Extractor):
    def extract(self, output_dir, context):
        CALLS.append("source")
        path = output_dir / "scene.ma"
        path.write_text("maya")
        return [ExtractedElement("source", path)]


class Broken(Extractor):
    def extract(self, output_dir, context):
        CALLS.append("broken")
        raise RuntimeError("disk full")


class Liar(Extractor):
    def extract(self, output_dir, context):
        return [self.element(output_dir / "never_written.abc")]


class Escapes(Extractor):
    def extract(self, output_dir, context):
        outside = output_dir.parent / "outside.abc"
        outside.write_text("x")
        return [self.element(outside)]


ALL = [
    Passes,
    Fails,
    Warns,
    Crashes,
    Fixable,
    Houdini,
    Optional,
    PackageHasAbc,
    Cache,
    Source,
    Broken,
    Liar,
    Escapes,
]


@pytest.fixture
def registry():
    CALLS.clear()
    reg = PluginRegistry()
    for cls in ALL:
        reg.register(cls)
    return reg


def test_validators_run_in_the_given_order(registry):
    runner = PublishRunner(registry, "maya")
    report = runner.validate(validators=["warns", "passes", "fails", "crashes"])
    assert CALLS == ["warns", "passes", "fails", "crashes"]
    states = [r.state for r in report.results]
    assert states == [
        ValidationState.WARNING,
        ValidationState.OK,
        ValidationState.FAILED,
        ValidationState.FAILED,
    ]
    assert [r.plugin for r in report.blocking] == ["fails", "crashes"]
    crash = report.results[3]
    assert "boom" in crash.message and "RuntimeError" in crash.detail
    assert report.results[2].items == ("a", "b")


def test_stop_on_failed(registry):
    runner = PublishRunner(registry, "maya")
    report = runner.validate(validators=["passes", "fails", "warns"], stop_on_failed=True)
    assert CALLS == ["passes", "fails"]
    assert report.stopped_early


def test_default_order_is_registry_order_filtered_by_dcc(registry):
    PublishRunner(registry, "maya").validate()
    assert CALLS == ["passes", "fails", "warns", "crashes", "fixable"]


def test_only_ignorable_failures_can_be_ignored(registry):
    runner = PublishRunner(registry, "maya")
    assert runner.validate(validators=["fixable"], ignore={"fixable"}).passed
    assert not runner.validate(validators=["fails"], ignore={"fails"}).passed


def test_fix_and_select_actions(registry):
    report = PublishRunner(registry, "maya").validate(validators=["fixable", "fails"])
    fixable, fails = report.results
    assert fixable.fix is not None and fixable.select is not None
    assert fails.fix is None and fails.select is None
    fixable.select()
    assert CALLS[-1] == "select:pCube1"
    fixed = fixable.fix()
    assert fixed.state is ValidationState.OK and fixed.fix is None


def test_a_fix_that_returns_nothing_is_a_failed_fix_not_a_crash(registry):
    class FixesNothing(Validator):
        name = "fixes_nothing"

        def check(self, context):
            return ValidationResult.failed("bad")

        def fix(self, context, result):
            return None

    result = FixesNothing().run(PublishRunner(registry, "maya").context())
    fixed = result.fix()
    assert fixed.state is ValidationState.FAILED
    assert "fix() must return a ValidationResult, got NoneType" in fixed.message


@pytest.mark.parametrize("broken", ["raises", "returns_nothing"])
def test_a_failed_fix_keeps_the_validators_ignorable_name_and_actions(registry, broken):
    class StrictFix(Validator):
        name = "strict_fix"
        ignorable = False

        def check(self, context):
            return ValidationResult.failed("bad", items=("pCube1",))

        def fix(self, context, result):
            if broken == "raises":
                raise RuntimeError("no luck")
            return None

        def select(self, context, result):
            CALLS.append("select")

    result = StrictFix().run(PublishRunner(registry, "maya").context())
    assert result.ignorable is False and result.plugin == "strict_fix"
    fixed = result.fix()
    assert fixed.state is ValidationState.FAILED and "could not fix" in fixed.message
    assert fixed.ignorable is False and fixed.plugin == "strict_fix"
    assert fixed.fix is not None and fixed.select is not None
    assert fixed.items == ("pCube1",)
    assert "could not fix" in fixed.fix().message


def test_missing_validator_blocks(registry):
    report = PublishRunner(registry, "maya").validate(validators=["nope"])
    assert not report.passed
    assert "not installed" in report.results[0].message


def test_run_extracts_into_output_dir_after_validation(registry, tmp_path):
    runner = PublishRunner(registry, "maya", studio_settings={"cache": {"frames": 48}})
    ctx = runner.context(name="hero", publish_version=7)
    out = tmp_path / "pub" / "v007"
    result = runner.run(
        out,
        ctx,
        validators=["passes", "warns", "packagehasabc"],
        extractors=["cache", "source"],
    )
    assert CALLS == ["passes", "warns", "cache", "source", "package"]
    assert result.ok
    assert result.elements == [("cache", out / "hero_v007.abc"), ("source", out / "scene.ma")]
    assert (out / "hero_v007.abc").read_text() == "48 ogawa"
    assert result.package_report.results[0].plugin == "packagehasabc"
    assert result.report.to_dict()["passed"] is True


def test_failed_validation_skips_extraction(registry, tmp_path):
    runner = PublishRunner(registry, "maya")
    result = runner.run(tmp_path, validators=["fails"], extractors=["source"])
    assert "source" not in CALLS
    assert result.elements == []
    assert not result.ok


def test_extractor_failures_are_collected(registry, tmp_path):
    runner = PublishRunner(registry, "maya")
    result = runner.run(
        tmp_path / "out",
        runner.context(name="a", publish_version=1),
        validators=[],
        extractors=["broken", "liar", "escapes", "source", "ghost"],
    )
    states = {x.plugin: x.state for x in result.extractions}
    assert states == {
        "broken": "failed",
        "liar": "failed",
        "escapes": "failed",
        "source": "ok",
        "ghost": "failed",
    }
    broken = result.extractions[0]
    assert "disk full" in broken.message and "Traceback" in broken.detail
    assert result.elements == [("source", tmp_path / "out" / "scene.ma")]
    assert not result.ok


def test_unknown_studio_settings_are_warned(registry, tmp_path):
    runner = PublishRunner(registry, "maya", studio_settings={"cache": {"fps": 24}})
    with pytest.warns(SettingsWarning, match="fps"):
        result = runner.run(
            tmp_path,
            runner.context(name="a", publish_version=1),
            validators=[],
            extractors=["cache"],
        )
    assert result.warnings == ["cache: project: unknown setting 'fps' ignored"]


class RecordingTransport(FilesystemTransport):
    def __init__(self):
        self.events = []

    def before_write(self, path):
        self.events.append(("before", Path(path).name))

    def after_write(self, paths):
        self.events.append(("after", sorted(Path(p).name for p in paths)))

    def ensure_local(self, path):
        self.events.append(("local", Path(path).name))
        return Path(path)


def test_transport_hooks_wrap_extraction(registry, tmp_path):
    transport = RecordingTransport()
    runner = PublishRunner(registry, "maya", transport=transport)
    runner.run(tmp_path / "v001", validators=[], extractors=["source"])
    assert transport.events == [("before", "v001"), ("after", ["scene.ma"])]


class AbcIn(Ingestor):
    roles = ("cache",)
    extensions = (".abc",)
    modes = ("import", "reference")

    def ingest(self, request, context):
        CALLS.append(f"ingest:{request.mode}:{request.path.name}")
        return self.stamp(request)


class WrongStamp(Ingestor):
    def ingest(self, request, context):
        return InputStamp("someone-else", request.number)


def test_ingest_returns_input_stamp(tmp_path):
    CALLS.clear()
    abc = tmp_path / "hero_v007.abc"
    abc.write_text("x")
    transport = RecordingTransport()
    stamp = run_ingest(
        AbcIn(),
        IngestRequest(PUBLISH_VERSION_ID, 7, "cache", abc, mode="reference"),
        transport=transport,
    )
    assert stamp.to_dict() == {"publish_version_id": PUBLISH_VERSION_ID, "number": 7}
    assert CALLS == ["ingest:reference:hero_v007.abc"]
    assert transport.events == [("local", "hero_v007.abc")]


def test_ingest_checks_acceptance_and_stamp(tmp_path):
    abc = tmp_path / "a.abc"
    abc.write_text("x")
    with pytest.raises(PluginFailure, match="cannot import"):
        run_ingest(AbcIn(), IngestRequest(PUBLISH_VERSION_ID, 1, "source", tmp_path / "a.fbx"))
    with pytest.raises(PluginFailure, match="cannot import"):
        run_ingest(AbcIn(), IngestRequest(PUBLISH_VERSION_ID, 1, "cache", tmp_path / "a.fbx"))
    # Another role's .abc is still an Alembic: it goes in, ranked below the role's own.
    run_ingest(AbcIn(), IngestRequest(PUBLISH_VERSION_ID, 1, "source", abc))
    with pytest.raises(PluginFailure, match="stamped"):
        run_ingest(WrongStamp(), IngestRequest(PUBLISH_VERSION_ID, 1, "cache", abc))


def test_no_settings_warnings_without_overrides(registry, tmp_path):
    runner = PublishRunner(registry, "maya")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        runner.run(
            tmp_path,
            runner.context(name="a", publish_version=1),
            validators=[],
            extractors=["cache"],
        )
