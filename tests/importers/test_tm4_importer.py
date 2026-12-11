"""TM4 -> TM5 importer tests against hand-made TM4 fixture projects.

The fixtures under tests/fixtures/tm4 match the JSON TM4 writes; see
tests/fixtures/tm4/build_fixtures.py for the TM4 code each file shape follows.
"""

from __future__ import annotations

import hashlib
import io
import json
import shutil
from collections import Counter
from pathlib import Path

import pytest

from tik_manager5.core.ids import is_id
from tik_manager5.importers.tm4 import Code, TM4Importer, run_import
from tik_manager5.importers.tm4.checks import windows_path_issues
from tik_manager5.store.memory import MemoryBackend, MemoryStore
from tik_manager5.store.port import ClaimState

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "tm4"
CLEAN = FIXTURES / "clean"
MESSY = FIXTURES / "messy"
COMMONS = FIXTURES / "commons"

BOB_MODEL = "work:tikDatabase/Assets/Characters/Bob/Bob/Model/maya/Bob_Model_main.twork"
BOB_MODEL_PUBS = "tikDatabase/Assets/Characters/Bob/Bob/Model/maya/publish/Bob_Model_main"
SHOT_WORK = (
    "work:tikDatabase/Shots/SQ010/SH0010/SH0010/Animation/houdini/SH0010_Animation_main.twork"
)


def snapshot(root: Path) -> dict[str, tuple[int, int]]:
    return {
        p.relative_to(root).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns)
        for p in root.rglob("*")
        if p.is_file()
    }


def records(store: MemoryStore, kind: str | None = None):
    return list(store.iter_records(kind))


def by_key(store: MemoryStore):
    return {r.meta["tm4"]["key"]: r for r in store.iter_records()}


@pytest.fixture
def clean_import():
    store = MemoryStore("importer")
    result = TM4Importer(CLEAN, commons=COMMONS).apply(store, "arda")
    return store, result


# --------------------------------------------------------------------------- dry run


def test_plan_counts_clean_project_and_writes_nothing():
    before = snapshot(FIXTURES)
    store = MemoryStore("importer")
    plan = TM4Importer(CLEAN, commons=COMMONS).plan(store)
    assert snapshot(FIXTURES) == before
    assert records(store) == [] and store.read_events() == []
    assert plan.problems == []
    assert plan.counts == {
        "project": 1,
        "principal": 3,
        "subproject": 7,
        "task": 3,
        "category": 4,
        "work": 3,
        "work_version": 6,
        "publish": 2,
        "publish_version": 3,
        "annotation": 11,  # 10 + the stable paths setting
    }
    assert plan.tm4_counts["work_version"] == 6
    assert plan.tm4_counts["category"] == 4 and plan.tm4_counts["publish"] == 2
    assert "TM5 records to create" in plan.format()


def test_plan_reports_every_problem_type():
    before = snapshot(MESSY)
    plan = TM4Importer(MESSY).plan()
    assert snapshot(MESSY) == before
    codes = plan.codes()
    for code in (
        Code.CORRUPT_JSON,
        Code.MISSING_WORK_FILE,
        Code.MISSING_PUBLISH_FILE,
        Code.DUPLICATE_TM4_ID,
        Code.WINDOWS_RESERVED_NAME,
        Code.PATH_TOO_LONG,
        Code.WORK_VERSION_GAP,
        Code.WORK_VERSION_DUPLICATE,
        Code.UNMAPPED_WORK_VERSION,
        Code.ORPHAN,
    ):
        assert codes[code] >= 1, code

    corrupt = {p.path for p in plan.by_code(Code.CORRUPT_JSON)}
    assert any(p.endswith("Rock_Model_broken.twork") for p in corrupt)  # truncated
    assert any(p.endswith("Tree_Model_main_v003.tpub") for p in corrupt)  # empty
    assert "v003, v004" in plan.by_code(Code.WORK_VERSION_GAP)[0].message
    assert "imported as v006" in plan.by_code(Code.WORK_VERSION_DUPLICATE)[0].message
    dup_ids = " ".join(p.message for p in plan.by_code(Code.DUPLICATE_TM4_ID))
    assert "subproject id 11" in dup_ids and "work id 30" in dup_ids
    assert "Tree_Model_main_v005.ma" in plan.by_code(Code.MISSING_WORK_FILE)[0].message
    assert "SOURCE_Tree_Model_main_v002.ma" in plan.by_code(Code.MISSING_PUBLISH_FILE)[0].message
    assert "AUX" in plan.by_code(Code.WINDOWS_RESERVED_NAME)[0].message
    # Corrupt files are not counted as records to create.
    assert plan.counts["work"] == 2 and plan.counts["publish_version"] == 2


def test_windows_path_issues():
    reserved, invalid = windows_path_issues("Assets/con.ma/LPT1/ok/trailing./a?b")
    assert reserved == ["con.ma", "LPT1", "trailing."]
    assert invalid == ["a?b"]
    assert windows_path_issues("Assets/Console/COM10/x") == ([], [])


def test_corrupt_project_structure_is_reported_not_fatal(tmp_path):
    root = tmp_path / "proj"
    shutil.copytree(CLEAN, root)
    (root / "tikDatabase" / "project_structure.json").write_text('{"id": 1, "subs": [')
    importer = TM4Importer(root)
    plan = importer.plan()
    assert plan.by_code(Code.CORRUPT_JSON)[0].path == "tikDatabase/project_structure.json"
    store = MemoryStore("importer")
    result = importer.apply(store, "arda")
    # Tasks and works are still found; their subprojects are rebuilt from the database paths.
    assert result.created["work"] == 3 and result.created["work_version"] == 6
    subprojects = {r.body["name"] for r in records(store, "subproject")}
    assert {"Assets", "Characters", "Bob", "Shots", "SQ010", "SH0010"} <= subprojects


# --------------------------------------------------------------------------- full import


def test_full_import_records(clean_import):
    store, result = clean_import
    counts = Counter(r.kind for r in records(store))
    assert counts == {
        "project": 1,
        "principal": 3,
        "subproject": 7,
        "task": 3,
        "category": 4,
        "work": 3,
        "work_version": 6,
        "publish": 2,
        "publish_version": 3,
        "annotation": 11,  # 10 + the stable paths setting
    }
    assert result.created == counts
    assert all(is_id(v) for v in result.values())
    keyed = by_key(store)

    project = keyed["project"]
    assert project.body["name"] == "clean"
    assert project.meta["tm4"] == {
        "id": 1001,
        "path": "tikDatabase/project_structure.json",
        "key": "project",
    }
    tm4 = project.body["settings"]["tm4"]
    assert tm4["structure"]["fps"] == 25
    assert tm4["task_metadata_overrides"] == {"Assets/Characters/Bob/Bob": {"fps": 30}}
    assert tm4["subproject_metadata"]["Shots/SQ010/SH0010"] == {"fps": 24}
    assert "empty" in tm4["commons"]["structures"]

    types = {r.body["name"]: r.body["subproject_type"] for r in records(store, "subproject")}
    assert types == {
        "Assets": "global",
        "Characters": "global",
        "Bob": "asset",
        "Props": "asset",
        "Shots": "global",
        "SQ010": "sequence",
        "SH0010": "shot",
    }
    bob_subproject = keyed["subproject:Assets/Characters/Bob"]
    assert bob_subproject.parent_id == keyed["subproject:Assets/Characters"].id
    assert bob_subproject.meta["tm4"]["id"] == 1004

    # One TM5 task per TM4 task; its categories are records of their own.
    tasks = {r.meta["tm4"]["key"]: r for r in records(store, "task")}
    assert {r.body["name"] for r in tasks.values()} == {"main", "Bob", "SH0010"}
    bob_task = tasks["task:Assets/Characters/Bob/Bob"]
    assert bob_task.body == {"name": "Bob"}
    assert bob_task.parent_id == bob_subproject.id
    assert bob_task.meta["tm4"]["id"] == 2002
    assert tasks["task:main"].parent_id == project.id
    categories = {
        (store.get_record(r.parent_id).body["name"], r.body["name"])
        for r in records(store, "category")
    }
    assert categories == {
        ("main", "Model"),
        ("Bob", "Model"),
        ("Bob", "Rig"),
        ("SH0010", "Animation"),
    }
    bob_model = keyed["category:Assets/Characters/Bob/Bob/Model"]
    assert bob_model.parent_id == bob_task.id

    work = keyed[BOB_MODEL]
    assert work.body == {"name": "Bob_Model_main", "dcc": "maya"}
    assert work.parent_id == bob_model.id
    assert work.meta["tm4"]["id"] == 3001

    work_versions = sorted(
        (r for r in records(store, "work_version") if r.parent_id == work.id),
        key=lambda r: r.body["number"],
    )
    assert [v.body["number"] for v in work_versions] == [1, 2, 3]
    v3 = work_versions[2].body
    assert v3["scene_path"] == (
        "Assets/Characters/Bob/Bob/Model/maya/Bob_Model_main/Bob_Model_main_v003.mb"
    )
    assert (CLEAN / v3["scene_path"]).is_file()
    assert v3["thumbnail"] == (
        "tikDatabase/Assets/Characters/Bob/Bob/Model/maya/thumbnails/"
        "Bob_Model_main_v003_thumbnail.jpg"
    )
    assert (CLEAN / v3["thumbnail"]).is_file()
    assert v3["author"] == "Arda Kutlu" and work_versions[2].created_by == "Arda Kutlu"
    assert v3["notes"] == "final" and v3["dcc_version"] == "2024"
    assert v3["file_format"] == ".mb" and v3["workstation"] == "WS02"
    assert work_versions[2].host == "WS02"
    assert v3["inputs"] == [] and v3["derived_from"] is None
    assert work_versions[1].meta["tm4"]["purgatory_path"].startswith(".purgatory/Assets/")


def test_publishes_publish_versions_and_elements(clean_import):
    from tik_manager5.engine.publishing import publish_id_for

    store, result = clean_import
    keyed = by_key(store)
    publish = keyed[BOB_MODEL.replace("work:", "publish:")]
    assert publish.body == {"name": "Bob_Model_main"}
    assert publish.parent_id == keyed[BOB_MODEL].id
    # The same id the engine gives a work's publish, so TM5 publishes land in it too.
    assert publish.id == publish_id_for(keyed[BOB_MODEL].id)
    # Bob_Rig_main never published: no publish record.
    rig = "work:tikDatabase/Assets/Characters/Bob/Bob/Rig/maya/Bob_Rig_main.twork"
    assert rig.replace("work:", "publish:") not in keyed

    pubs = sorted(
        (r for r in records(store, "publish_version") if r.parent_id == publish.id),
        key=lambda r: r.body["number"],
    )
    assert [p.body["number"] for p in pubs] == [1, 2]
    work_versions = {
        r.body["number"]: r.id
        for r in records(store, "work_version")
        if r.parent_id == keyed[BOB_MODEL].id
    }
    # TM4 work_version numbers map to the imported work version ids.
    assert pubs[0].body["work_version_id"] == work_versions[1]
    assert pubs[1].body["work_version_id"] == work_versions[3]

    body = pubs[1].body
    assert body["author"] == "Arda Kutlu" and body["dcc"] == "maya"
    assert body["entry"] == "source"
    roles = [e["role"] for e in body["elements"]]
    assert roles == ["source", "alembic"]
    source = body["elements"][0]
    assert source["path"] == (
        "Assets/Characters/Bob/Bob/Model/maya/publish/Bob_Model_main/SOURCE_Bob_Model_main_v002.mb"
    )
    data = (CLEAN / source["path"]).read_bytes()
    assert source["sha256"] == hashlib.sha256(data).hexdigest()
    assert source["size"] == len(data)
    assert pubs[1].meta["tm4"]["id"] == 4002
    assert pubs[1].meta["tm4"]["path"] == f"{BOB_MODEL_PUBS}/Bob_Model_main_v002.tpub"
    assert pubs[1].meta["tm4"]["live"] is True
    assert pubs[0].meta["tm4"]["promoted"] is True


def test_claims_and_pointers(clean_import):
    store, result = clean_import
    keyed = by_key(store)
    work_id = keyed[BOB_MODEL].id
    claims = store.list_claims(work_id)
    assert [c.number for c in claims] == [1, 2, 3]
    assert all(c.state == ClaimState.RECORDED for c in claims)
    work_version_ids = {r.id for r in records(store, "work_version") if r.parent_id == work_id}
    assert {c.record_id for c in claims} == work_version_ids
    assert store.highest_claimed(work_id) == 3  # TM5 continues at v004

    latest = store.read_pointer(f"latest/{work_id}")
    assert store.get_record(latest.value).body["number"] == 3

    publish_id = keyed[BOB_MODEL.replace("work:", "publish:")].id
    assert [c.number for c in store.list_claims(publish_id)] == [1, 2]
    live = store.get_record(store.read_pointer(f"live/{publish_id}").value)
    assert live.body["number"] == 2  # live.json names publish 4002
    promoted = store.get_record(store.read_pointer(f"promoted/{publish_id}").value)
    assert promoted.body["number"] == 1  # promoted.json names publish 4001
    shot_publish = keyed[SHOT_WORK.replace("work:", "publish:")].id
    assert (
        store.get_record(store.read_pointer(f"live/{shot_publish}").value).meta["tm4"]["id"] == 4003
    )
    assert store.read_pointer(f"promoted/{shot_publish}") is None
    assert result.pointers[f"live/{publish_id}"] == live.id
    assert result.pointers[f"promoted/{publish_id}"] == promoted.id


def test_annotations_for_deleted_and_labels(clean_import):
    store, _ = clean_import
    keyed = by_key(store)
    notes = {
        (store.get_record(a.parent_id).kind, a.body["field"], str(a.body["value"]))
        for a in records(store, "annotation")
        if not a.body["field"].startswith("metadata.")
    }
    assert notes == {
        ("subproject", "deleted", "True"),  # Props: "deleted": true in project_structure.json
        ("work_version", "deleted", "True"),  # Bob_Model_main v002, file in .purgatory
        ("task", "label", "Shot 10"),  # nice_name differs from name
        # TM4 kept LIVE / PROMOTED folders: the project keeps them (stable paths).
        ("project", "setting.publish.stable_paths", "live_promoted"),
    }
    # promoted.json is a promoted/ pointer, not an annotation (test_claims_and_pointers).
    deleted = {a.parent_id for a in records(store, "annotation") if a.body["field"] == "deleted"}
    v2 = next(
        r
        for r in records(store, "work_version")
        if r.parent_id == keyed[BOB_MODEL].id and r.body["number"] == 2
    )
    assert deleted == {keyed["subproject:Assets/Props"].id, v2.id}


def test_events_one_per_record(clean_import):
    store, _ = clean_import
    events = store.read_events()
    assert len(events) == len(records(store))
    assert all(e.type == "record.created" and e.actor == "importer" for e in events)
    for event in events:
        record = store.get_record(event.record_id)
        assert event.payload == {"kind": record.kind, "parent_id": record.parent_id}


def test_principals_never_carry_passwords(clean_import):
    store, _ = clean_import
    principals = {r.body["name"]: r for r in records(store, "principal")}
    assert set(principals) == {"Admin", "Arda Kutlu", "Adam"}
    arda = principals["Arda Kutlu"]
    assert arda.body == {
        "name": "Arda Kutlu",
        "principal_type": "user",
        "email": "arda@example.com",
    }
    assert arda.meta["tm4"]["permission_level"] == 3
    dumped = json.dumps([r.to_dict() for r in records(store)])
    assert "7110eda4d09e062aa5e4a390b0a572ac0d2c0220" not in dumped
    assert '"pass"' not in dumped


def test_users_from_history_when_no_commons():
    store = MemoryStore("importer")
    TM4Importer(MESSY).apply(store, "arda")
    names = {r.body["name"] for r in records(store, "principal")}
    assert names == {"Admin", "Ghost User", "Other User"}


def test_database_argument_accepts_commons_folder():
    importer = TM4Importer(CLEAN, COMMONS)
    assert importer.commons == COMMONS and importer.database is None
    assert importer.plan().counts["principal"] == 3


# --------------------------------------------------------------------------- idempotence


def test_reimport_is_a_noop(clean_import):
    store, first = clean_import
    before = [r.to_dict() for r in records(store)]
    events = len(store.read_events())
    pointers = dict(store.backend.pointers)

    second = TM4Importer(CLEAN, commons=COMMONS).apply(store, "arda")
    assert sum(second.created.values()) == 0
    assert dict(second) == dict(first)
    assert [r.to_dict() for r in records(store)] == before
    assert len(store.read_events()) == events
    assert dict(store.backend.pointers) == pointers
    plan = TM4Importer(CLEAN, commons=COMMONS).plan(store)
    assert plan.counts == {} and plan.skipped_existing == sum(first.created.values())


def test_reimport_after_more_tm4_work(tmp_path):
    root = tmp_path / "clean"
    shutil.copytree(CLEAN, root)
    store = MemoryStore("importer")
    TM4Importer(root, commons=COMMONS).apply(store, "arda")

    # The studio keeps using TM4: v004 of Bob_Model_main, publish v003, which goes live.
    work_json = root / BOB_MODEL.removeprefix("work:")
    data = json.loads(work_json.read_text())
    v4 = dict(data["versions"][-1], version_number=4, notes="after import")
    v4["scene_path"] = "Bob_Model_main/Bob_Model_main_v004.ma"
    data["versions"].append(v4)
    work_json.write_text(json.dumps(data, indent=4))
    scene = root / data["path"] / v4["scene_path"]
    scene.write_text("v4")
    pub_dir = root / BOB_MODEL_PUBS
    pub = json.loads((pub_dir / "Bob_Model_main_v002.tpub").read_text())
    pub.update(publish_id=4004, version_number=3, work_version=4, elements=[])
    (pub_dir / "Bob_Model_main_v003.tpub").write_text(json.dumps(pub, indent=4))
    live = json.loads((pub_dir / "live.json").read_text())
    live.update(publish_id=4004, version_number=3)
    (pub_dir / "live.json").write_text(json.dumps(live, indent=4))

    again = TM4Importer(root, commons=COMMONS).apply(store, "arda")
    assert again.created == {"work_version": 1, "publish_version": 1}
    keyed = by_key(store)
    work_id = keyed[BOB_MODEL].id
    assert [c.number for c in store.list_claims(work_id)] == [1, 2, 3, 4]
    latest = store.get_record(store.read_pointer(f"latest/{work_id}").value)
    assert latest.body["number"] == 4 and latest.body["notes"] == "after import"
    publish_id = keyed[BOB_MODEL.replace("work:", "publish:")].id
    live_pub = store.get_record(store.read_pointer(f"live/{publish_id}").value)
    assert live_pub.body["number"] == 3
    assert live_pub.body["work_version_id"] == latest.id


def test_tm5_numbers_win_over_late_tm4_versions(tmp_path):
    """TM5 already saved v004 when TM4 also made a v004: TM5 keeps it, the TM4 one is reported."""
    root = tmp_path / "clean"
    shutil.copytree(CLEAN, root)
    backend = MemoryBackend()
    TM4Importer(root, commons=COMMONS).apply(MemoryStore("importer", backend), "arda")
    tm5 = MemoryStore("artist", backend)
    work_id = by_key(tm5)[BOB_MODEL].id
    tm5.claim(work_id, 4, "artist-token", {"user": "adam"})

    work_json = root / BOB_MODEL.removeprefix("work:")
    data = json.loads(work_json.read_text())
    data["versions"].append(dict(data["versions"][-1], version_number=4))
    work_json.write_text(json.dumps(data, indent=4))

    result = TM4Importer(root, commons=COMMONS).apply(MemoryStore("importer", backend), "arda")
    assert result.created == {}
    collision = result.by_code(Code.CLAIM_COLLISION)
    assert len(collision) == 1 and "adam" in collision[0].message
    assert tm5.list_claims(work_id)[-1].owner_token == "artist-token"


def test_interrupted_import_resumes(clean_import):
    """A record written before its claim was promoted gets the claim fixed on re-import."""
    store, _ = clean_import
    keyed = by_key(store)
    work_id = keyed[BOB_MODEL].id
    del store.backend.claims[(work_id, 3)]
    TM4Importer(CLEAN, commons=COMMONS).apply(store, "arda")
    claim = store.list_claims(work_id)[-1]
    assert claim.number == 3 and claim.state == ClaimState.RECORDED
    assert store.get_record(claim.record_id).body["number"] == 3


def test_revived_in_tm4_after_import(tmp_path):
    root = tmp_path / "clean"
    shutil.copytree(CLEAN, root)
    store = MemoryStore("importer")
    TM4Importer(root, commons=COMMONS).apply(store, "arda")
    structure = root / "tikDatabase" / "project_structure.json"
    data = json.loads(structure.read_text())
    data["subs"][0]["subs"][1]["deleted"] = False
    structure.write_text(json.dumps(data, indent=4))

    result = TM4Importer(root, commons=COMMONS).apply(store, "arda")
    assert result.created == {"annotation": 1}
    props = by_key(store)["subproject:Assets/Props"].id
    values = [a.body["value"] for a in records(store, "annotation") if a.parent_id == props]
    assert sorted(values) == [False, True]


def test_reimport_applies_values_tm4_changed_back(tmp_path):
    """A studio still on TM4 deletes, restores and deletes again; changes fps 30, 25, 30;
    omits a task then makes it active; relabels it. Each re-import mirrors TM4's value,
    even one an earlier import already wrote, and nothing is written when TM4 is unchanged."""
    from tik_manager5.engine import Engine, Principal

    root = tmp_path / "clean"
    shutil.copytree(CLEAN, root)
    structure = root / "tikDatabase" / "project_structure.json"
    ttask = root / "tikDatabase" / "Assets" / "Characters" / "Bob" / "Bob.ttask"
    store = MemoryStore("importer")

    def run(deleted, fps, state, nice_name):
        data = json.loads(structure.read_text())
        data["subs"][0]["subs"][1]["deleted"] = deleted
        structure.write_text(json.dumps(data, indent=4))
        task = json.loads(ttask.read_text())
        task.update(metadata_overrides={"fps": fps}, state=state, nice_name=nice_name)
        ttask.write_text(json.dumps(task, indent=4))
        result = TM4Importer(root, commons=COMMONS).apply(store, "arda")
        keyed = by_key(store)
        engine = Engine(store, root, Principal("reader"))
        props = keyed["subproject:Assets/Props"].id
        bob = keyed["task:Assets/Characters/Bob/Bob"].id
        effective = (
            engine.is_deleted(props),
            engine.metadata(bob).get("fps"),
            engine.index.status(bob),
            engine.index.label(bob),
        )
        return result.created.get("annotation", 0), effective

    assert run(True, 30, "omitted", "Bobby")[1] == (True, 30, "omitted", "Bobby")
    assert run(False, 25, "active", "Bob") == (4, (False, 25, None, "Bob"))
    assert run(True, 30, "omitted", "Bobby") == (4, (True, 30, "omitted", "Bobby"))
    assert run(True, 30, "omitted", "Bobby") == (0, (True, 30, "omitted", "Bobby"))
    plan = TM4Importer(root, commons=COMMONS).plan(store)
    assert plan.counts == {}
    props = by_key(store)["subproject:Assets/Props"].id
    values = [
        a.body["value"]
        for a in records(store, "annotation")
        if a.parent_id == props and a.body["field"] == "deleted"
    ]
    assert values == [True, False, True]


def test_reimport_clears_a_removed_metadata_override(tmp_path):
    """An override TM4 no longer has is unset on re-import, so the record inherits again
    as it does in TM4; putting it back sets it again."""
    from tik_manager5.engine import Engine, Principal

    root = tmp_path / "clean"
    shutil.copytree(CLEAN, root)
    structure = root / "tikDatabase" / "project_structure.json"
    ttask = root / "tikDatabase" / "Assets" / "Characters" / "Bob" / "Bob.ttask"
    store = MemoryStore("importer")

    def set_override(overrides):
        task = json.loads(ttask.read_text())
        task["metadata_overrides"] = overrides
        ttask.write_text(json.dumps(task, indent=4))

    def effective(key):
        bob = by_key(store)["task:Assets/Characters/Bob/Bob"].id
        return Engine(store, root, Principal("reader")).metadata(bob).get(key)

    TM4Importer(root, commons=COMMONS).apply(store, "arda")
    assert effective("fps") == 30
    set_override({})
    plan = TM4Importer(root, commons=COMMONS).plan(store)
    result = TM4Importer(root, commons=COMMONS).apply(store, "arda")
    assert result.created == {"annotation": 1} == plan.counts
    assert effective("fps") == 25  # the project root's, as in TM4
    assert TM4Importer(root, commons=COMMONS).plan(store).counts == {}
    assert TM4Importer(root, commons=COMMONS).apply(store, "arda").created == {}
    set_override({"fps": 30})
    assert TM4Importer(root, commons=COMMONS).apply(store, "arda").created == {"annotation": 1}
    assert effective("fps") == 30

    # A subproject's override that TM4 dropped: its tasks inherit the root's again.
    assert effective("mode") == "asset"
    data = json.loads(structure.read_text())
    del data["subs"][0]["mode"]
    structure.write_text(json.dumps(data, indent=4))
    assert TM4Importer(root, commons=COMMONS).apply(store, "arda").created == {"annotation": 1}
    assert effective("mode") == "global"


def test_reimport_keeps_a_tm5_change_until_tm4_changes(tmp_path):
    """A label set in TM5 after the import survives a re-import while TM4's stays the same;
    a later TM4 change supersedes it (no conflict)."""
    from tik_manager5.engine import Engine, Principal, actor_for

    root = tmp_path / "clean"
    shutil.copytree(CLEAN, root)
    backend = MemoryBackend()
    TM4Importer(root, commons=COMMONS).apply(MemoryStore("importer", backend), "arda")
    reader = Principal("arda")
    tm5 = Engine(MemoryStore(actor_for(reader, "WS09"), backend), root, reader)
    bob = by_key(tm5.store)["task:Assets/Characters/Bob/Bob"].id
    tm5.rename(bob, "Bob (TM5)")

    TM4Importer(root, commons=COMMONS).apply(MemoryStore("importer", backend), "arda")
    tm5.refresh()
    assert tm5.index.label(bob) == "Bob (TM5)"

    ttask = root / "tikDatabase" / "Assets" / "Characters" / "Bob" / "Bob.ttask"
    task = json.loads(ttask.read_text())
    task["nice_name"] = "Bob (TM4)"
    ttask.write_text(json.dumps(task, indent=4))
    result = TM4Importer(root, commons=COMMONS).apply(MemoryStore("importer", backend), "arda")
    assert result.created == {"annotation": 1}
    tm5.refresh()
    assert tm5.index.label(bob) == "Bob (TM4)"
    assert tm5.index.conflicts(bob, "label") == []


def test_reimport_scans_the_store_once(tmp_path):
    """plan and apply read the store's records in one scan each: the annotation mirror
    uses the annotations that scan found."""
    root = tmp_path / "clean"
    shutil.copytree(CLEAN, root)
    backend = MemoryBackend()
    TM4Importer(root, commons=COMMONS).apply(MemoryStore("importer", backend), "arda")
    ttask = root / "tikDatabase" / "Assets" / "Characters" / "Bob" / "Bob.ttask"
    task = json.loads(ttask.read_text())
    task.update(metadata_overrides={"fps": 25}, nice_name="Bobby")
    ttask.write_text(json.dumps(task, indent=4))

    class Counting(MemoryStore):
        scans: list = []

        def iter_records(self, kind=None):
            self.scans.append(kind)
            return super().iter_records(kind)

    store = Counting("importer", backend)
    plan = TM4Importer(root, commons=COMMONS).plan(store)
    assert store.scans == [None]
    result = TM4Importer(root, commons=COMMONS).apply(store, "arda")
    assert store.scans == [None, None]
    assert plan.counts == result.created == {"annotation": 2}
    assert TM4Importer(root, commons=COMMONS).apply(store, "arda").created == {}


def test_annotation_mirror_sees_the_annotations_an_apply_writes():
    """The mirror is built from the scan, so an annotation written during the same apply
    must be added to it, also after the event log has been read."""
    from tik_manager5.core.ids import new_id
    from tik_manager5.core.records import Record
    from tik_manager5.importers.tm4.importer import _Annotations

    store = MemoryStore("importer")
    mirror = _Annotations(store, [])
    target = new_id()
    assert mirror.last_imported(target, "fps") is None  # loads the (empty) event log
    record = Record.new(
        "annotation",
        target,
        "arda",
        {"field": "fps", "value": 25},
        {"tm4": {"key": "annotation:fps=25:task:Assets/Bob/Bob"}},
    )
    store.put_record(record)
    mirror.add(record, store.append_event("record.created", record.id, {"kind": "annotation"}))
    assert mirror.last_imported(target, "fps") == record
    assert mirror.latest_ids(target, "fps") == [record.id]


# --------------------------------------------------------------------------- messy import


def test_messy_import_skips_corrupt_and_renumbers():
    store = MemoryStore("importer")
    result = TM4Importer(MESSY).apply(store, "arda")
    assert result.by_code(Code.CORRUPT_JSON)
    assert not any("Rock_Model_broken" in k for k in result)
    keyed = by_key(store)
    tree = keyed["work:tikDatabase/Assets/Tree/Tree/Model/maya/Tree_Model_main.twork"]
    work_versions = [r for r in records(store, "work_version") if r.parent_id == tree.id]
    numbers = sorted(v.body["number"] for v in work_versions)
    assert numbers == [1, 2, 5, 6]
    renumbered = next(v for v in work_versions if v.body["number"] == 6)
    assert renumbered.meta["tm4"]["original_number"] == 2
    assert renumbered.body["notes"] == "save B"
    assert [c.number for c in store.list_claims(tree.id)] == [1, 2, 5, 6]

    pubs = {r.body["number"]: r.body for r in records(store, "publish_version")}
    assert set(pubs) == {1, 2}
    assert pubs[2]["work_version_id"] is None  # names v009, which never existed
    assert pubs[2]["elements"][0]["sha256"] is None  # file missing
    assert pubs[1]["elements"][0]["sha256"] is not None
    ghost = keyed["subproject:Assets/Ghost"]
    assert ghost.body["subproject_type"] == "asset"


@pytest.mark.parametrize("root", [CLEAN, MESSY])
def test_reader_walks_the_database_once(monkeypatch, root):
    from tik_manager5.importers.tm4 import reader as reader_module

    def per_kind():
        r = reader_module._Reader(root, root / reader_module.DATABASE_DIR, None)
        r.read_structure()
        r.read_tasks()
        r.read_works()
        r.read_publish_versions()
        r.read_users()
        r.add_history_users()
        r.infer_subproject_types()
        r.read_settings()
        return r.p

    expected = per_kind()
    walks = []
    real_rglob = Path.rglob

    def counting_rglob(self, pattern):
        walks.append(pattern)
        return real_rglob(self, pattern)

    monkeypatch.setattr(Path, "rglob", counting_rglob)
    model = reader_module.read_project(root)
    assert walks == ["*"]
    assert model == expected
    assert list(model.tasks) == list(expected.tasks)
    assert list(model.works) == list(expected.works)
    assert list(model.publish_versions) == list(expected.publish_versions)


# --------------------------------------------------------------------------- CLI


def test_run_import_dry_run():
    out = io.StringIO()
    code = run_import([str(MESSY), "--dry-run"], out=out)
    assert code == 0
    text = out.getvalue()
    assert "corrupt_json" in text and "work_version_gap" in text


def test_run_import_writes_through_store_factory(tmp_path):
    made = {}

    def factory(root, actor):
        made["root"], made["actor"] = root, actor
        made.setdefault("store", MemoryStore(actor))
        return made["store"]

    out = io.StringIO()
    args = [
        str(CLEAN),
        "--database",
        str(COMMONS),
        "--metadata-root",
        str(tmp_path / "meta"),
        "--principal",
        "arda",
    ]
    assert run_import(args, store_factory=factory, out=out) == 0
    assert made["root"] == tmp_path / "meta" and made["actor"] == "arda"
    assert len(records(made["store"], "work_version")) == 6
    assert "work_version: 6" in out.getvalue()
    # A dry run reads the injected store even though no metadata folder exists for it.
    out = io.StringIO()
    assert run_import([*args, "--dry-run"], store_factory=factory, out=out) == 2
    assert "already imported, skipped:" in out.getvalue()


def test_run_import_default_file_store(tmp_path):
    """The CLI's default store opener writes into a real FileStore."""
    import shutil

    from tik_manager5.importers.tm4.cli import run_import
    from tik_manager5.store.fs import FileStore

    src = Path(__file__).parent.parent / "fixtures" / "tm4" / "clean"
    project = tmp_path / "proj"
    shutil.copytree(src, project)
    meta = tmp_path / "meta"
    code = run_import([str(project), "--metadata-root", str(meta), "--principal", "arda"])
    assert code in (0, 1)
    store = FileStore(meta, "check")
    assert any(True for _ in store.iter_records("work_version"))


def test_run_import_dry_run_reads_the_existing_store(tmp_path):
    """A dry run over an already-imported project plans against its store: nothing new,
    exit code 2. A dry run on a fresh project creates no metadata root."""
    import shutil

    project = tmp_path / "proj"
    shutil.copytree(CLEAN, project)
    base = [str(project), "--database", str(COMMONS), "--principal", "arda"]
    out = io.StringIO()
    assert run_import([*base, "--dry-run"], out=out) == 0
    assert not (project / ".tik").exists()
    assert run_import(base, out=io.StringIO()) in (0, 1)
    out = io.StringIO()
    assert run_import([*base, "--dry-run"], out=out) == 2
    assert "already imported, skipped:" in out.getvalue()


def test_metadata_becomes_inherited_annotations(clean_import):
    """TM4's root, subproject and task metadata arrive as metadata.<key> annotations and
    resolve as TM4 resolves them: the nearest value wins."""
    from tik_manager5.engine import Engine, Principal

    store, _ = clean_import
    keyed = by_key(store)
    meta = {
        (store.get_record(a.parent_id).meta["tm4"]["key"], a.body["field"], str(a.body["value"]))
        for a in records(store, "annotation")
        if a.body["field"].startswith("metadata.")
    }
    assert meta == {
        ("project", "metadata.mode", "global"),
        ("project", "metadata.fps", "25"),
        ("project", "metadata.resolution", "[1920, 1080]"),
        ("subproject:Assets", "metadata.mode", "asset"),
        ("subproject:Shots", "metadata.mode", "shot"),
        ("subproject:Shots/SQ010/SH0010", "metadata.fps", "24"),
        ("task:Assets/Characters/Bob/Bob", "metadata.fps", "30"),
    }
    engine = Engine(store, CLEAN, Principal("reader"))
    shot = engine.metadata(keyed["subproject:Shots/SQ010/SH0010"].id)
    assert shot.values == {"mode": "shot", "resolution": [1920, 1080], "fps": 24}
    assert shot.item("fps").overridden and shot.item("fps").inherited == 25
    assert shot.item("mode").source.label == "Shots"
    bob = engine.metadata(keyed["task:Assets/Characters/Bob/Bob"].id)
    assert bob.get("fps") == 30 and bob.get("mode") == "asset"


def test_localized_versions_import_as_local_without_absolute_paths(tmp_path):
    """TM4's Localization, never synced (TM5-134): storage local, no local path in records,
    never live, and the report says so."""
    root = tmp_path / "clean"
    shutil.copytree(CLEAN, root)
    cache = "C:/Users/arda/tik_cache/Clean"
    work_json = root / BOB_MODEL.removeprefix("work:")
    data = json.loads(work_json.read_text())
    data["versions"][-1].update(localized=True, localized_path=f"{cache}/v003.mb")
    work_json.write_text(json.dumps(data, indent=4))
    (root / data["path"] / data["versions"][-1]["scene_path"]).unlink()
    pub_path = root / BOB_MODEL_PUBS / "Bob_Model_main_v002.tpub"
    pub = json.loads(pub_path.read_text())
    pub.update(localized=True, localized_path=f"{cache}/publish/v002")
    pub_path.write_text(json.dumps(pub, indent=4))
    package = root / pub["path"] / "Bob_Model_main"
    for name in ("SOURCE_Bob_Model_main_v002.mb", "ALEMBIC_Bob_Model_main_v002.abc"):
        (package / name).unlink()

    store = MemoryStore("importer")
    result = TM4Importer(root, commons=COMMONS).apply(store, "arda")
    localized = result.by_code(Code.LOCALIZED)
    assert len(localized) == 2 and all("never synced" in p.message for p in localized)
    assert not result.by_code(Code.MISSING_PUBLISH_FILE)
    keyed = by_key(store)
    work_versions = sorted(
        (r for r in records(store, "work_version") if r.parent_id == keyed[BOB_MODEL].id),
        key=lambda r: r.body["number"],
    )
    v3 = work_versions[-1]
    assert v3.body["storage"] == "local" and v3.host == "WS02"
    assert v3.meta["tm4"]["localized"] is True and "localized_path" not in v3.meta["tm4"]
    assert "storage" not in work_versions[0].body
    pubs = {
        r.body["number"]: r
        for r in records(store, "publish_version")
        if r.parent_id == keyed[BOB_MODEL.replace("work:", "publish:")].id
    }
    assert pubs[2].body["storage"] == "local" and "storage" not in pubs[1].body
    # Published from v003, saved on WS02: that machine holds the cache, not the importer's.
    assert pubs[2].host == "WS02"
    assert all(not e["path"].startswith("C:") for e in pubs[2].body["elements"])
    for record in store.iter_records():
        assert "tik_cache" not in json.dumps({"body": record.body, "meta": record.meta})
    publish_id = pubs[2].parent_id
    assert store.read_pointer(f"live/{publish_id}").value == pubs[1].id


def test_localized_publish_with_unhashed_elements_can_be_sent(tmp_path):
    """A TM4 cache-only publish has elements with no sha256 (they were not on disk at
    import). Once its package is copied into the project, Send hashes it there and records
    the real hashes instead of refusing."""
    from tik_manager5.engine import Engine, Principal
    from tik_manager5.engine.publishing import hash_file

    root = tmp_path / "clean"
    shutil.copytree(CLEAN, root)
    pub_path = root / BOB_MODEL_PUBS / "Bob_Model_main_v002.tpub"
    pub = json.loads(pub_path.read_text())
    pub.update(localized=True, localized_path="C:/Users/arda/tik_cache/Clean/publish/v002")
    pub_path.write_text(json.dumps(pub, indent=4))
    source = root / pub["path"] / "Bob_Model_main" / "SOURCE_Bob_Model_main_v002.mb"
    aside = tmp_path / source.name
    source.rename(aside)

    store = MemoryStore("importer")
    TM4Importer(root, commons=COMMONS).apply(store, "arda")
    keyed = by_key(store)
    publish_id = keyed[BOB_MODEL.replace("work:", "publish:")].id
    (pv,) = [
        r
        for r in records(store, "publish_version")
        if r.parent_id == publish_id and r.body["number"] == 2
    ]
    assert pv.body["storage"] == "local"
    shas = {e["role"]: e["sha256"] for e in pv.body["elements"]}
    assert shas["source"] is None and shas["alembic"] is not None

    aside.rename(source)
    engine = Engine(store, root, Principal("arda"), studio=None, local_files=tmp_path / "c")
    (result,) = engine.send([pv.id])
    assert (result.ok, result.outcome) == (True, "sent"), result.message
    assert engine.locate(pv.id).where == "origin"
    storage = engine.index.value(pv.id, "storage")
    assert storage["elements"] == {"source": hash_file(source)[0], "alembic": shas["alembic"]}
    assert "None" not in json.dumps(storage)


@pytest.mark.parametrize("damage", ["none", "studio_differs", "copy_truncated"])
def test_unhashed_publish_is_sent_against_the_local_package(tmp_path, monkeypatch, damage):
    """A TM4 cache-only publish whose package is in this machine's local area: Send checks
    the studio's copy against the local files (a different or truncated copy is refused,
    live stays) and records the local files' hashes."""
    from tik_manager5.engine import Engine, Principal
    from tik_manager5.engine.publishing import hash_file
    from tik_manager5.localization import send as send_mod

    root = tmp_path / "clean"
    shutil.copytree(CLEAN, root)
    pub_path = root / BOB_MODEL_PUBS / "Bob_Model_main_v002.tpub"
    pub = json.loads(pub_path.read_text())
    pub.update(localized=True, localized_path="C:/Users/arda/tik_cache/Clean/publish/v002")
    for element in pub["elements"]:
        element["path"] = element["path"].replace("Bob_Model_main/", "Bob_Model_main/v002/")
    pub_path.write_text(json.dumps(pub, indent=4))
    studio = root / pub["path"] / "Bob_Model_main"
    names = ("SOURCE_Bob_Model_main_v002.mb", "ALEMBIC_Bob_Model_main_v002.abc")
    aside = tmp_path / "v002"
    aside.mkdir()
    for name in names:
        (studio / name).rename(aside / name)

    store = MemoryStore("importer")
    TM4Importer(root, commons=COMMONS).apply(store, "arda")
    keyed = by_key(store)
    publish_id = keyed[BOB_MODEL.replace("work:", "publish:")].id
    (pv,) = [
        r
        for r in records(store, "publish_version")
        if r.parent_id == publish_id and r.body["number"] == 2
    ]
    assert all(e["sha256"] is None for e in pv.body["elements"])
    live = store.read_pointer(f"live/{publish_id}").value
    engine = Engine(store, root, Principal("arda"), studio=None, local_files=tmp_path / "c")
    rel_dir = pv.body["elements"][0]["path"].rsplit("/", 1)[0]
    local = engine.local.area(pv).path(rel_dir)
    local.parent.mkdir(parents=True)
    shutil.copytree(aside, local)
    if damage == "studio_differs":
        (studio / "v002").mkdir()
        (studio / "v002" / names[0]).write_bytes(b"partial")
        (studio / "v002" / names[1]).write_bytes((aside / names[1]).read_bytes())
    elif damage == "copy_truncated":
        real = send_mod._copy_file

        def truncate(src, dst, progress=None):
            real(src, dst, progress)
            dst.write_bytes(dst.read_bytes()[:3])

        monkeypatch.setattr(send_mod, "_copy_file", truncate)

    (result,) = engine.send([pv.id])
    if damage == "none":
        assert (result.ok, result.outcome) == (True, "sent"), result.message
        storage = engine.index.value(pv.id, "storage")
        assert storage["elements"] == {
            "source": hash_file(local / names[0])[0],
            "alembic": hash_file(local / names[1])[0],
        }
        return
    assert not result.ok
    assert ("different" if damage == "studio_differs" else "did not arrive intact") in (
        result.message
    )
    assert store.read_pointer(f"live/{publish_id}").value == live
    assert engine.index.value(pv.id, "storage") is None
    if damage == "copy_truncated":
        assert not (studio / "v002").exists()
        assert not [p for p in studio.iterdir() if p.name.endswith(send_mod.TEMP_SUFFIX)]


def test_package_check_skips_hashes_that_were_never_recorded(tmp_path):
    from tik_manager5.localization.publish import _check_elements

    folder = tmp_path / "v002"
    folder.mkdir()
    (folder / "a.mb").write_text("a")
    elements = [{"role": "source", "path": "pub/v002/a.mb", "sha256": None, "size": None}]
    assert _check_elements(folder, "pub/v002", elements) == []
    elements.append({"role": "abc", "path": "pub/v002/b.abc", "sha256": None, "size": None})
    assert _check_elements(folder, "pub/v002", elements) == ["abc: b.abc did not arrive"]
