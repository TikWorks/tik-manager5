"""Regenerate the hand-made TM4 fixture projects in this folder.

TM4's own object layer cannot run here (``tik_manager4/dcc/extension_core.py``
imports Qt at module level), so these projects are written by hand to match the
JSON TM4 writes. Every file goes through ``json.dump(data, f, indent=4)`` like
``tik_manager4/core/io.py::IO._dump_json``. The shape of each file follows:

- project_structure.json: ``objects/main.py::create_project`` and
  ``objects/subproject.py::Subproject.get_sub_tree`` (id/name/path/subs plus
  overridden metadata such as ``mode`` and ``deleted`` on each node).
- <task>.ttask: ``objects/subproject.py::Subproject.add_task`` (the add_property block).
- <work>.twork: ``objects/category.py::Category.__add_work_properties`` and the
  ``version_dict`` in ``objects/work.py::Work.new_version``; names from
  ``Work.construct_names`` (``<task>_<category>_<name>``, ``_v###``) and
  ``WorkVersion.to_dict`` for the saved keys.
- <work>_v###.tpub: ``objects/publisher.py::Publisher.reserve`` / ``publish`` and
  ``extract_core.py::ExtractCore.resolve_output`` (``<TYPE>_<work>_v###<ext>``
  inside ``<publish path>/<work>/``).
- live.json / promoted.json: ``objects/version.py::PublishVersion.make_live`` /
  ``promote`` (the non-"active branching" form).
- users.json: ``defaults/users.json`` plus ``User.create_new_user`` (email).

Run: ``python tests/fixtures/tm4/build_fixtures.py``
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

HERE = Path(__file__).parent
PASS = "7110eda4d09e062aa5e4a390b0a572ac0d2c0220"  # TM4's default "1234" hash


def dump(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="\n") as f:
        json.dump(data, f, indent=4)


def touch(path: Path, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text or f"fixture file {path.name}\n", newline="\n")


def task(name, task_id, sub_id, sub_path, categories, creator="Admin", **extra):
    data = {
        "name": name,
        "nice_name": extra.pop("nice_name", name),
        "creator": creator,
        "task_id": task_id,
        "subproject_id": sub_id,
        "categories": categories,
        "path": sub_path,
        "file_name": f"{name}.ttask",
        "metadata_overrides": extra.pop("metadata_overrides", {}),
        "state": "active",
    }
    data.update(extra)
    return data


def version(work, n, user, ext, dcc_version, notes="", deleted=False, workstation="WS01"):
    return {
        "version_number": n,
        "user": user,
        "scene_path": f"{work}/{work}_v{n:03d}{ext}",
        "file_format": ext,
        "notes": notes,
        "dcc_version": dcc_version,
        "localized": False,
        "localized_path": "",
        "previews": {},
        "thumbnail": f"thumbnails/{work}_v{n:03d}_thumbnail.jpg",
        "workstation": workstation,
        "deleted": deleted,
    }


def work(name, work_id, task_name, task_id, category, dcc, path, versions, creator="Admin"):
    return {
        "name": name,
        "creator": creator,
        "category": category,
        "dcc": dcc,
        "dcc_version": versions[0]["dcc_version"] if versions else "NA",
        "versions": versions,
        "work_id": work_id,
        "task_name": task_name,
        "task_id": task_id,
        "path": path,
        "state": "working",
    }


def publish(
    name,
    pub_id,
    n,
    work_version,
    category,
    dcc,
    work_path,
    task_name,
    task_id,
    elements,
    creator="Admin",
    notes="",
    deleted=False,
):
    return {
        "name": name,
        "creator": creator,
        "category": category,
        "dcc": dcc,
        "publish_id": pub_id,
        "version_number": n,
        "work_version": work_version,
        "task_name": task_name,
        "task_id": task_id,
        "path": f"{work_path}/publish",
        "dcc_version": "2024",
        "elements": [
            {
                "name": etype.capitalize(),
                "type": etype,
                "suffix": ext,
                "path": f"{name}/{etype.upper()}_{name}_v{n:03d}{ext}",
                "bundled": False,
                "bundle_info": {},
                "bundle_match_id": 0,
            }
            for etype, ext in elements
        ],
        "validations": {},
        "notes": notes or "[Auto Generated]",
        "thumbnail": f"thumbnails/{name}_v{n:03d}.jpg",
        "deleted": deleted,
    }


def write_work(root: Path, data, make_files=True, missing=()):
    db = root / "tikDatabase"
    dump(db / data["path"] / f"{data['name']}.twork", data)
    for v in data["versions"]:
        scene = root / data["path"] / v["scene_path"]
        if v["version_number"] in missing:
            continue
        if v["deleted"]:
            scene = root / ".purgatory" / data["path"] / v["scene_path"]
        if make_files:
            touch(scene)
            touch(db / data["path"] / v["thumbnail"], "jpg")


def write_publish(root: Path, data, missing=False):
    db = root / "tikDatabase"
    folder = db / data["path"] / data["name"]
    dump(folder / f"{data['name']}_v{data['version_number']:03d}.tpub", data)
    if not missing:
        for el in data["elements"]:
            touch(root / data["path"] / el["path"])
    touch(db / data["path"] / data["thumbnail"], "jpg")


def live(data):
    return {
        "publish_id": data["publish_id"],
        "name": data["name"],
        "path": data["path"],
        "version_number": data["version_number"],
        "elements": data["elements"],
    }


def build_commons():
    commons = HERE / "commons"
    shutil.rmtree(commons, ignore_errors=True)
    dump(
        commons / "users.json",
        {
            "Admin": {"initials": "admin", "pass": PASS, "permissionLevel": 3},
            "Arda Kutlu": {
                "initials": "ak",
                "pass": PASS,
                "permissionLevel": 3,
                "email": "arda@example.com",
            },
            "Adam": {"initials": "an", "pass": PASS, "permissionLevel": 1, "email": ""},
        },
    )
    dump(
        commons / "structures.json",
        {"empty": {"name": "Empty Project", "path": "", "subs": []}},
    )
    dump(commons / "metadata.json", {"fps": {"default": 24.0, "type": "float"}})


def build_clean():
    root = HERE / "clean"
    shutil.rmtree(root, ignore_errors=True)
    db = root / "tikDatabase"
    dump(
        db / "project_structure.json",
        {
            "id": 1001,
            "name": "clean",
            "path": "",
            "mode": "global",
            "resolution": [1920, 1080],
            "fps": 25,
            "subs": [
                {
                    "id": 1002,
                    "name": "Assets",
                    "path": "Assets",
                    "subs": [
                        {
                            "id": 1003,
                            "name": "Characters",
                            "path": "Assets/Characters",
                            "subs": [
                                {
                                    "id": 1004,
                                    "name": "Bob",
                                    "path": "Assets/Characters/Bob",
                                    "subs": [],
                                }
                            ],
                        },
                        {
                            "id": 1005,
                            "name": "Props",
                            "path": "Assets/Props",
                            "subs": [],
                            "deleted": True,
                        },
                    ],
                    "mode": "asset",
                },
                {
                    "id": 1006,
                    "name": "Shots",
                    "path": "Shots",
                    "subs": [
                        {
                            "id": 1007,
                            "name": "SQ010",
                            "path": "Shots/SQ010",
                            "subs": [
                                {
                                    "id": 1008,
                                    "name": "SH0010",
                                    "path": "Shots/SQ010/SH0010",
                                    "subs": [],
                                    "fps": 24,
                                }
                            ],
                        }
                    ],
                    "mode": "shot",
                },
            ],
        },
    )
    dump(db / "project_settings.json", {"commons_id": "abc123", "commons_name": "commons"})
    dump(
        db / "category_definitions.json",
        {"Model": {"type": "asset", "extracts": ["source", "alembic"]}},
    )

    dump(db / "main.ttask", task("main", 2001, 1001, "", ["Model"]))
    dump(
        db / "Assets/Characters/Bob/Bob.ttask",
        task(
            "Bob",
            2002,
            1004,
            "Assets/Characters/Bob",
            ["Model", "Rig"],
            metadata_overrides={"fps": 30},
        ),
    )
    dump(
        db / "Shots/SQ010/SH0010/SH0010.ttask",
        task("SH0010", 2003, 1008, "Shots/SQ010/SH0010", ["Animation"], nice_name="Shot 10"),
    )

    bob = "Assets/Characters/Bob/Bob/Model/maya"
    wm = "Bob_Model_main"
    write_work(
        root,
        work(
            wm,
            3001,
            "Bob",
            2002,
            "Model",
            "maya",
            bob,
            [
                version(wm, 1, "Arda Kutlu", ".ma", "2024", "first"),
                version(wm, 2, "Adam", ".ma", "2024", "oops", deleted=True),
                version(wm, 3, "Arda Kutlu", ".mb", "2024", "final", workstation="WS02"),
            ],
        ),
    )
    rig = "Assets/Characters/Bob/Bob/Rig/maya"
    write_work(
        root,
        work(
            "Bob_Rig_main",
            3002,
            "Bob",
            2002,
            "Rig",
            "maya",
            rig,
            [version("Bob_Rig_main", 1, "Adam", ".ma", "2024")],
            creator="Adam",
        ),
    )
    shot = "Shots/SQ010/SH0010/SH0010/Animation/houdini"
    wa = "SH0010_Animation_main"
    write_work(
        root,
        work(
            wa,
            3003,
            "SH0010",
            2003,
            "Animation",
            "houdini",
            shot,
            [
                version(wa, 1, "Admin", ".hip", "20.0"),
                version(wa, 2, "Admin", ".hip", "20.0"),
            ],
        ),
    )

    p1 = publish(
        wm,
        4001,
        1,
        1,
        "Model",
        "maya",
        bob,
        "Bob",
        2002,
        [("source", ".ma"), ("alembic", ".abc")],
        creator="Arda Kutlu",
    )
    p2 = publish(
        wm,
        4002,
        2,
        3,
        "Model",
        "maya",
        bob,
        "Bob",
        2002,
        [("source", ".mb"), ("alembic", ".abc")],
        creator="Arda Kutlu",
    )
    p3 = publish(wa, 4003, 1, 2, "Animation", "houdini", shot, "SH0010", 2003, [("source", ".hip")])
    for p in (p1, p2, p3):
        write_publish(root, p)
    dump(db / bob / "publish" / wm / "live.json", live(p2))
    dump(db / bob / "publish" / wm / "promoted.json", live(p1))
    dump(db / shot / "publish" / wa / "live.json", live(p3))


def build_messy():
    root = HERE / "messy"
    shutil.rmtree(root, ignore_errors=True)
    db = root / "tikDatabase"
    long_name = "L" + "o" * 225 + "ng"
    dump(
        db / "project_structure.json",
        {
            "id": 9001,
            "name": "messy",
            "path": "",
            "mode": "global",
            "subs": [
                {
                    "id": 10,
                    "name": "Assets",
                    "path": "Assets",
                    "mode": "asset",
                    "subs": [
                        {"id": 11, "name": "Tree", "path": "Assets/Tree", "subs": []},
                        {"id": 11, "name": "Rock", "path": "Assets/Rock", "subs": []},
                        {"id": 12, "name": "AUX", "path": "Assets/AUX", "subs": []},
                        {
                            "id": 13,
                            "name": long_name,
                            "path": f"Assets/{long_name}",
                            "subs": [],
                        },
                    ],
                }
            ],
        },
    )
    dump(db / "Assets/Tree/Tree.ttask", task("Tree", 20, 11, "Assets/Tree", ["Model"]))
    dump(db / "Assets/Rock/Rock.ttask", task("Rock", 21, 11, "Assets/Rock", ["Model"]))
    # A task whose subproject is missing from project_structure.json.
    dump(db / "Assets/Ghost/Ghost.ttask", task("Ghost", 22, 99, "Assets/Ghost", ["Model"]))

    tree = "Assets/Tree/Tree/Model/maya"
    wt = "Tree_Model_main"
    # The lost-save bug: two saves both took v002, and v003/v004 never landed.
    versions = [
        version(wt, 1, "Ghost User", ".ma", "2024"),
        version(wt, 2, "Ghost User", ".ma", "2024", "save A"),
        version(wt, 2, "Other User", ".ma", "2024", "save B"),
        version(wt, 5, "Ghost User", ".ma", "2024"),
    ]
    versions[2]["scene_path"] = f"{wt}/{wt}_v002_B.ma"
    write_work(root, work(wt, 30, "Tree", 20, "Model", "maya", tree, versions), missing=(5,))
    rock = "Assets/Rock/Rock/Model/maya"
    wr = "Rock_Model_main"
    write_work(
        root,
        work(wr, 30, "Rock", 21, "Model", "maya", rock, [version(wr, 1, "Ghost User", ".ma", "")]),
    )
    # TM4 writes JSON in place; an interrupted save leaves a truncated file.
    broken = db / rock / "Rock_Model_broken.twork"
    broken.write_text('{\n    "name": "Rock_Model_broken",\n    "versi', newline="\n")

    p1 = publish(wt, 40, 1, 1, "Model", "maya", tree, "Tree", 20, [("source", ".ma")])
    p2 = publish(wt, 41, 2, 9, "Model", "maya", tree, "Tree", 20, [("source", ".ma")])
    write_publish(root, p1)
    write_publish(root, p2, missing=True)
    empty = db / tree / "publish" / wt / f"{wt}_v003.tpub"
    empty.write_text("", newline="\n")


if __name__ == "__main__":
    build_commons()
    build_clean()
    build_messy()
