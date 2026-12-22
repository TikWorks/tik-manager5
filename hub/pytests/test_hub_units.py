"""The hub's pieces that need no window: settings, DCC lookup, scene text, smoke run."""

from __future__ import annotations

import json
import os

from tik_manager5_hub.dccs import DccResolver, normalise_dcc, pick_version
from tik_manager5_hub.settings import HubSettings
from tik_manager5_hub.views.dcc_bar import scene_text


def test_settings_round_trip_keeps_unknown_keys(tmp_path):
    path = tmp_path / "hub.json"
    path.write_text(json.dumps({"python": "C:/py/python.exe", "theme": "light"}))
    settings = HubSettings.load(path)
    assert settings.theme == "light"
    settings.remember_project("D:/jobs/a")
    settings.remember_project("D:/jobs/b")
    settings.remember_project("D:/jobs/a")
    settings.save()
    data = json.loads(path.read_text())
    assert data["recent_projects"] == ["D:/jobs/a", "D:/jobs/b"]
    assert data["python"] == "C:/py/python.exe"


def test_two_hubs_saving_keep_each_others_changes(tmp_path):
    """One hub per DCC plus the standalone one: a hub closing late writes only what it
    changed, not its stale copy of what another hub saved meanwhile."""
    from tik_manager5_hub.layout import ui_state

    path = tmp_path / "hub.json"
    seed = HubSettings.load(path)
    seed.remember_project("/jobs/old", "id-old")
    seed.remember_project("/jobs/keep", "id-keep")
    seed.save()
    a, b = HubSettings.load(path), HubSettings.load(path)
    b.remember_project("/jobs/x", "id-x")
    b.remember_selection("/jobs/x", {"node_id": "n1"})
    b.theme = "dark"
    ui_state(b).setdefault("projects", {})["/jobs/x"] = {"splitter": [1, 2]}
    b.save()
    a.forget_project("/jobs/old")
    ui_state(a)["density"] = "compact"
    ui_state(a).setdefault("projects", {})["/jobs/keep"] = {"splitter": [3, 4]}
    a.save()
    again = HubSettings.load(path)
    assert again.recent_projects == ["/jobs/x", "/jobs/keep"]
    assert again.selection_for("/jobs/x") == {"node_id": "n1"}
    assert set(again.project_ids.values()) == {"id-old", "id-keep", "id-x"}
    assert again.theme == "dark"
    assert ui_state(again)["density"] == "compact"
    assert set(ui_state(again)["projects"]) == {"/jobs/x", "/jobs/keep"}
    # A later save of b does not bring back what a forgot, nor undo a's density.
    b.remember_project("/jobs/y")
    b.save()
    again = HubSettings.load(path)
    assert again.recent_projects == ["/jobs/y", "/jobs/x", "/jobs/keep"]
    assert ui_state(again)["density"] == "compact"


def test_a_save_keeps_the_order_the_hub_last_used_its_projects_in(tmp_path):
    """The per-root dicts evict the oldest entry first: a project re-opened since the last
    save is the newest in the file too, not left where it was first added."""
    from tik_manager5_hub.settings import MAX_RECENT, _key

    path = tmp_path / "hub.json"
    settings = HubSettings.load(path)
    for i in range(3 * MAX_RECENT):
        settings.remember_project(f"/j/p{i}", f"id{i}")
        settings.remember_selection(f"/j/p{i}", {"node_id": f"n{i}"})
    settings.save()
    settings.remember_project("/j/p0", "id0")
    settings.remember_selection("/j/p0", {"node_id": "n0"})
    settings.save()
    settings = HubSettings.load(path)  # the next day
    settings.remember_project("/j/new", "new")
    settings.remember_selection("/j/new", {"node_id": "new"})
    settings.save()
    again = HubSettings.load(path)
    assert again.project_ids[_key("/j/p0")] == "id0"
    assert again.selection_for("/j/p0") == {"node_id": "n0"}
    assert _key("/j/p1") not in again.project_ids
    assert _key("/j/p1") not in again.last_selection


def test_a_project_pushed_off_one_hubs_list_stays_when_another_opened_it(tmp_path):
    """A hub that drops its oldest root for size has not forgotten it: another hub that
    has just opened that root again keeps it, in the recent list and the per-root dicts."""
    from tik_manager5_hub.layout import ui_state
    from tik_manager5_hub.settings import MAX_RECENT

    path = tmp_path / "hub.json"
    seed = HubSettings.load(path)
    for i in range(3 * MAX_RECENT - 1, -1, -1):
        seed.remember_project(f"/p/P{i}")
        seed.remember_selection(f"/p/P{i}", {"node_id": f"n{i}"})
        ui_state(seed).setdefault("projects", {})[f"id{i}"] = {"n": i}
    seed.save()
    assert seed.recent_projects == [f"/p/P{i}" for i in range(MAX_RECENT)]
    a, b = HubSettings.load(path), HubSettings.load(path)
    oldest = f"/p/P{MAX_RECENT - 1}"
    b.remember_project(oldest)
    b.remember_selection("/p/P29", {"node_id": "b"})
    b_projects = ui_state(b)["projects"]
    b_projects["id29"] = dict(b_projects.pop("id29"), n="b")
    b.save()
    a.remember_project("/p/new")  # pushes ``oldest`` off a's list
    a.remember_selection("/p/new", {"node_id": "new"})  # drops /p/P29, a's oldest
    a_projects = ui_state(a)["projects"]
    a_projects["new"] = {"n": "new"}
    a_projects.pop(next(iter(a_projects)))  # as save_project_layout does past MAX_PROJECTS
    a.save()
    again = HubSettings.load(path)
    assert again.recent_projects == [
        "/p/new",
        oldest,
        *(f"/p/P{i}" for i in range(MAX_RECENT - 2)),
    ]
    assert again.selection_for("/p/P29") == {"node_id": "b"}
    assert again.selection_for("/p/new") == {"node_id": "new"}
    assert len(again.last_selection) == 3 * MAX_RECENT
    assert again.selection_for("/p/P28") == {}  # the oldest one nobody used again
    projects = ui_state(again)["projects"]
    assert projects["id29"] == {"n": "b"} and projects["new"] == {"n": "new"}
    assert len(projects) == 3 * MAX_RECENT and "id28" not in projects
    # A root a hub forgot goes, also when it was not the last on its list.
    a.forget_project("/p/P3")
    a.save()
    assert "/p/P3" not in HubSettings.load(path).recent_projects


def test_each_hub_saves_through_its_own_temp_file(tmp_path, monkeypatch):
    path = tmp_path / "hub.json"
    written = []
    real = os.replace

    def replace(src, dst):
        written.append(os.path.basename(src))
        real(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    for pid in (101, 202):
        monkeypatch.setattr(os, "getpid", lambda pid=pid: pid)
        HubSettings.load(path).save()
    assert written == ["hub.json.101.tmp", "hub.json.202.tmp"]
    assert [p.name for p in tmp_path.iterdir()] == ["hub.json"]


def test_unreadable_settings_give_defaults(tmp_path):
    path = tmp_path / "hub.json"
    path.write_text("{ not json")
    assert HubSettings.load(path).theme == "system"


def test_pick_version_matches_the_scene_or_refuses():
    found = [
        r"D:\Program Files\Maya2026\bin\maya.exe",
        r"D:\Program Files\Maya2027\bin\maya.exe",
    ]
    assert pick_version(found, "2027").endswith(r"Maya2027\bin\maya.exe")
    assert pick_version(found, None).endswith(r"Maya2027\bin\maya.exe")
    assert pick_version(found, "2024") is None
    # A path that names no version may be the one wanted: Krita (x64) is not Krita 64.
    krita = r"C:\Program Files\Krita (x64)\bin\krita.exe"
    assert pick_version([krita], "5.2.2") == krita
    assert pick_version(["2027", "2025.3"], "2026") is None  # versioned settings keys
    # One that names the wanted major wins over one that names none.
    blender = r"C:\Program Files\Blender Foundation\Blender 4.2\blender.exe"
    assert pick_version([krita, blender], "4.2.0") == blender


def test_a_scene_opens_in_the_cinema_4d_of_its_year():
    c2023 = r"C:\Program Files\Maxon Cinema 4D 2023\Cinema 4D.exe"
    c2024 = r"C:\Program Files\Maxon Cinema 4D 2024\Cinema 4D.exe"
    assert pick_version([c2023, c2024], "2023.2.1") == c2023
    assert pick_version([c2023, c2024], "2025.0.1") is None


def test_a_dcc_whose_path_names_no_version_opens_a_versioned_scene():
    def resolver(platform, present):
        import fnmatch

        return DccResolver(
            platform=platform,
            env=lambda name: r"C:\Program Files" if name == "ProgramFiles" else None,
            drives=[],
            exists=lambda p: p in present,
            globber=lambda pattern: [p for p in present if fnmatch.fnmatch(p, pattern)],
        )

    linux = resolver("linux", {"/usr/bin/blender", "/usr/bin/krita"})
    assert linux.resolve("blender", "4.2.0").path == "/usr/bin/blender"
    assert linux.resolve("krita", "5.2.2").path == "/usr/bin/krita"
    c4d = r"C:\Program Files\Maxon Cinema 4D 2024\Cinema 4D.exe"
    painter = r"C:\Program Files\Adobe\Adobe Substance 3D Painter\Adobe Substance 3D Painter.exe"
    windows = resolver("win32", {c4d, painter})
    assert windows.resolve("cinema4d", "2024.1.0").path == c4d
    assert windows.resolve("substance", "10.1.2").path == painter


def test_only_local_fixed_drives_are_searched(monkeypatch):
    """A mapped network drive that is down stalls every look at it: never probe drives."""
    import importlib
    import sys

    from tik_manager5_hub import dccs

    detect = importlib.import_module("tik_manager5.integrations.detect")

    probed = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(detect, "windows_fixed_drives", lambda: ["C", "D"])
    monkeypatch.setattr(os.path, "isdir", lambda p: probed.append(p) or True)
    assert dccs._fixed_drives() == ["C:", "D:"]
    assert probed == []


def test_maya_on_another_drive_is_found():
    present = {r"D:\Program Files\Maya2027\bin\maya.exe"}

    def globber(pattern):
        import fnmatch

        return [p for p in present if fnmatch.fnmatch(p.lower(), pattern.lower())]

    resolver = DccResolver(
        platform="win32",
        env=lambda name: r"C:\Program Files" if name == "ProgramFiles" else None,
        drives=["C:", "D:"],
        exists=lambda p: p in present,
        globber=globber,
    )
    found = resolver.resolve("maya", "2027")
    assert found is not None and found.path == r"D:\Program Files\Maya2027\bin\maya.exe"
    assert found.source == "install folder"


def test_settings_path_wins(tmp_path):
    exe = tmp_path / "maya.exe"
    exe.write_text("")
    resolver = DccResolver({"maya": str(exe)}, platform="linux", env=lambda _n: None)
    assert resolver.resolve("maya").source == "settings"


def test_normalise_dcc():
    assert normalise_dcc("Maya") == "maya"
    assert normalise_dcc("houdini_fx") == "houdini"
    assert normalise_dcc("", "/x/shot.blend") == "blender"


def test_scene_text():
    assert scene_text({"scene": "", "modified": False, "context": None})[0] == "Untitled scene"
    title, detail = scene_text(
        {
            "scene": "/p/a.ma",
            "modified": True,
            "context": {
                "work_name": "anim_Layout_main",
                "number": 3,
                "path": ["Seq", "SH01", "anim"],
                "category": "Layout",
            },
        }
    )
    assert title == "anim_Layout_main v003 (unsaved changes)"
    assert detail == "Seq / SH01 / anim / Layout"


def test_smoke_opens_the_project(project, capsys):
    from tik_manager5_hub.app import main

    assert main(["--smoke", str(project[0])]) == 0
    out = capsys.readouterr().out
    assert "records in the tree" in out and "smoke ok" in out


def test_a_dcc_that_fails_after_connecting_leaves_the_hub_on_its_own(qtbot, tmp_path, monkeypatch):
    """The warning says the hub opens on its own: it must not then work through the DCC,
    which may already have a hub attached (TM5-155)."""
    from PySide6.QtWidgets import QApplication, QMessageBox

    from tik_manager5_hub import api as api_module
    from tik_manager5_hub import main_window, settings
    from tik_manager5_hub.api import HubError
    from tik_manager5_hub.app import main

    class Dcc:
        dcc = {"hub_attached": True}

        def raw(self, method, **params):
            raise HubError("no answer", "DccUnreachable")

    class Local:
        def hello(self):
            pass

        def close_project(self):
            pass

    class Background:
        def shutdown(self):
            pass

    built = []

    class Window:
        def __init__(self, api, hub_settings):
            built.append(api)
            self.api = api
            self.background = Background()

        def __getattr__(self, name):
            return lambda *args, **kwargs: None

    local = Local()
    warned = []
    monkeypatch.setattr(settings, "default_path", lambda: tmp_path / "hub.json")
    monkeypatch.setattr(api_module, "connect_dcc", lambda runtime_dir: Dcc())
    monkeypatch.setattr(api_module, "local_api", lambda: local)
    monkeypatch.setattr(main_window, "MainWindow", Window)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warned.append(args[2]))
    monkeypatch.setattr(QApplication, "exec", lambda self: 0)
    assert main(["--runtime-dir", str(tmp_path)]) == 0
    assert "opens on its own" in warned[0]
    assert built == [local]


def test_subproject_icons_follow_tm4(qtbot):
    from tik_manager5_hub.views.icons import icon_kind, subproject_pixmap

    assert [icon_kind(t) for t in ("asset", "prop", "sequence", "season", "shot")] == [
        "asset",
        "asset",
        "sequence",
        "episode",
        "shot",
    ]
    assert icon_kind("global") == icon_kind("") == icon_kind(None) == icon_kind("build")
    assert icon_kind("Shot") == "shot"
    live = subproject_pixmap("shot", 16, ratio=2.0)
    assert (live.width(), live.devicePixelRatio()) == (32, 2.0)
    ghost = subproject_pixmap("shot", 16, deleted=True, ratio=2.0)
    assert live.toImage() != ghost.toImage()
    # The cut-outs are transparent: the reel's top hole shows the panel behind it.
    image = live.toImage()
    assert image.pixelColor(15, 5).alpha() == 0 and image.pixelColor(15, 12).alpha() == 255


def test_dcc_paths_per_version_win_for_their_version():
    from tik_manager5_hub.dccs import DccResolver, executable_key, split_executable_key

    def resolver(configured):
        return DccResolver(
            configured, exists=lambda p: True, env=lambda k: None, drives=[], globber=lambda p: []
        )

    both = resolver({"maya": "/any", "maya@2025": "/m25", "maya@2027": "/m27"})
    assert both.resolve("maya", "2027").path == "/m27"
    assert both.resolve("maya", "2025.3").path == "/m25"
    assert both.resolve("maya", "2026").path == "/any"
    assert both.resolve("maya").path == "/any"
    versions_only = resolver({"maya@2025": "/m25", "maya@2027": "/m27"})
    assert versions_only.resolve("maya").path == "/m27"  # the newest
    assert executable_key("Maya", "2027") == "maya@2027" and executable_key("nuke") == "nuke"
    assert split_executable_key("houdini@20.5") == ("houdini", "20.5")


def test_a_pinned_version_is_kept_for_a_dcc_found_on_path():
    """Found on a Windows PC: the task pins Maya 2030, nothing has it, and the hub opened
    the Maya 2026 on PATH. A DCC on PATH must fit the pin like any other."""
    from tik_manager5_hub.dccs import DccResolver

    maya26 = "/usr/autodesk/maya2026/bin"
    resolver = DccResolver(
        {},
        platform="linux",
        exists=lambda p: p.replace("\\", "/") == f"{maya26}/maya",
        env=lambda k: maya26 if k == "PATH" else None,
        drives=[],
        globber=lambda p: [],
    )
    assert resolver.resolve("maya", None, pinned="2030") is None
    found = resolver.resolve("maya", None, pinned="2026")
    assert found.path.replace("\\", "/") == f"{maya26}/maya"
    assert resolver.resolve("maya").path.replace("\\", "/") == f"{maya26}/maya"


def test_a_pinned_version_decides_which_dcc_opens_a_scene():
    """TM5-153: the project pins Maya 2025, so a scene saved in 2027 opens in 2025."""
    from tik_manager5_hub.dccs import DccResolver

    def resolver(configured, installed=()):
        return DccResolver(
            configured,
            platform="linux",
            exists=lambda p: True,
            env=lambda k: None,
            drives=[],
            globber=lambda p: list(installed) if "maya" in p else [],
        )

    paths = resolver({"maya@2025": "/m25", "maya@2026": "/m26", "maya@2027": "/m27"})
    assert paths.resolve("maya", "2027", pinned="2025").path == "/m25"
    assert paths.resolve("maya", "2026.1", pinned=">=2025,<2027").path == "/m26"
    assert paths.resolve("maya", "2027", pinned=">=2025,<2027").path == "/m26"  # newest allowed
    assert paths.resolve("maya", "2027", pinned="nonsense").path == "/m27"  # unreadable pin
    installed = [
        "/usr/autodesk/maya2024/bin/maya",
        "/usr/autodesk/maya2025/bin/maya",
        "/usr/autodesk/maya2027/bin/maya",
    ]
    found = resolver({}, installed)
    assert found.resolve("maya", "2027", pinned="2025").path.endswith("maya2025/bin/maya")
    assert found.resolve("maya", None, pinned="2026") is None  # not installed here
    assert resolver({"maya": "/opt/maya2027/bin/maya"}).resolve("maya", pinned="2025") is None
    assert resolver({"maya": "/opt/custom/maya"}).resolve("maya", pinned="2025").path == (
        "/opt/custom/maya"
    )  # a path that names no version is trusted


def test_versions_in_install_paths():
    from tik_manager5_hub.dccs import version_in_path

    assert version_in_path(r"C:\Program Files\Autodesk\Maya2027\bin\maya.exe") == "2027"
    assert version_in_path(r"C:\Program Files\Nuke15.1v3\Nuke15.1.exe") == "15.1v3"
    assert version_in_path("/opt/hfs20.0.506/bin/houdinifx") == "20.0.506"
    assert version_in_path(r"D:\Blender Foundation\Blender 4.2\blender.exe") == "4.2"
    assert version_in_path("/usr/bin/blender") == ""
    assert version_in_path(r"C:\Program Files\Maxon Cinema 4D 2023\Cinema 4D.exe") == "2023"
    assert version_in_path("/opt/Mari7.0v1/mari") == "7.0v1"
    # A user folder that starts like a DCC name is not a version.
    assert version_in_path(r"C:\Users\mario2\AppData\Local\Programs\Krita\bin\krita.exe") == ""


def test_viewer_for_file_types(tmp_path):
    from tik_manager5_hub.dccs import viewer_for

    assert viewer_for("a/b/char.abc") == "alembic_viewer"
    assert viewer_for("a/b/char.usdc") == "usd_viewer"
    assert viewer_for("a/b/char.FBX") == "fbx_viewer"
    assert viewer_for("a/b/plate.1001.exr") == "sequence_viewer"
    assert viewer_for("a/b/plate.####.exr") == "sequence_viewer"
    assert viewer_for("a/b/still.png") == "image_viewer"
    assert viewer_for("a/b/review.mov") == "video_player"
    assert viewer_for("a/b/scene.ma") is None
    frames = tmp_path / "frames"
    frames.mkdir()
    for n in (1, 2):
        (frames / f"f.{n:04d}.exr").write_text("")
    assert viewer_for(str(frames)) == "sequence_viewer"


def test_sequence_text_names_range_colorspace_and_holes():
    from tik_manager5_hub.views.details_panel import sequence_text

    element = {
        "sequence": {
            "pattern": "plate.####.exr",
            "first": 1001,
            "last": 1010,
            "count": 8,
            "missing": [[1004, 1004], [1007, 1008]],
            "missing_count": 3,
        },
        "colorspace": "ACEScg",
    }
    assert sequence_text(element) == (
        "plate.####.exr, frames 1001-1010 (8), ACEScg; 3 missing: 1004, 1007-1008"
    )
    assert sequence_text({"path": "hero.abc"}) == ""


def test_unprotected_inputs_read_as_such():
    from tik_manager5_hub.views.dependencies_dialog import node_texts
    from tik_manager5_hub.views.inventory_dialog import how_text

    assert how_text({"mode": "reference", "unsafe": True}) == (
        "Reference, work version (unprotected)"
    )
    node = {"kind": "work_version", "unsafe": True, "number": 3, "live_number": 5}
    node.update(work_name="rig_Rig_main", category="Rig", out_of_date=True)
    assert node_texts(node, "up")[2:] == [
        "work v003",
        "v005",
        "behind its newest, unprotected work version",
    ]


def test_element_text_says_what_made_it():
    from tik_manager5_hub.views.details_panel import element_text

    assert element_text({"extractor": "alembic"}) == "Made by alembic"
    assert element_text({"preview": True, "extractor": "playblast"}) == "Preview by playblast"
    assert element_text({"bundled": True, "files": 3, "extractor": "usd"}) == "Made by usd, 3 files"
    assert element_text({"role": "model"}) == ""
    assert element_text({"preview": True, "extractor": "preview", "bundled": True, "files": 2}) == (
        "Preview, 2 files"
    )


def test_dropped_names_and_paths(tmp_path):
    from PySide6.QtCore import QMimeData, QUrl

    from tik_manager5_hub.actions import work_name_for
    from tik_manager5_hub.views.works_panel import dropped_paths

    folder = tmp_path / "SH010 plate"
    folder.mkdir()
    assert work_name_for(str(folder)) == "SH010_plate"
    assert work_name_for("/in/client brief v2.pdf") == "client_brief_v2"
    assert work_name_for("/in/---.pdf") == "file"
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(folder)), QUrl("https://example.com/a.png")])
    assert dropped_paths(mime) == [str(folder)]
    assert dropped_paths(QMimeData()) == []


def test_delivery_text():
    from tik_manager5_hub.views.details_panel import delivery_text

    body = {
        "delivery": {"source_path": "/in/SH010_plate", "vendor": "ACME"},
        "scene_files": {"a": 1},
    }
    assert delivery_text(body) == "Delivered by ACME: SH010_plate, 1 file"
    assert delivery_text({"delivery": {"source_path": "/in/x.pdf"}}) == "Copied in from x.pdf"
    assert delivery_text({}) == ""


def test_a_project_found_at_a_new_root_replaces_its_old_entry(tmp_path):
    settings = HubSettings.load(tmp_path / "hub.json")
    settings.remember_project("D:/jobs/a", "project-a")
    settings.remember_project("D:/jobs/b", "project-b")
    settings.add_bookmark("D:/jobs/a")
    settings.remember_selection("D:/jobs/a", {"node_id": "n1"})
    assert settings.remember_project("E:/archive/a", "project-a") == [
        os.path.normcase(os.path.normpath("D:/jobs/a"))
    ]
    assert settings.recent_projects == ["E:/archive/a", "D:/jobs/b"]
    assert settings.bookmarks == [os.path.normpath("E:/archive/a")]
    assert settings.selection_for("E:/archive/a") == {"node_id": "n1"}
    settings.save()
    assert HubSettings.load(tmp_path / "hub.json").project_ids == settings.project_ids


def test_the_project_opened_most_recently_is_not_forgotten_first(tmp_path):
    from tik_manager5_hub.settings import MAX_RECENT, _key

    settings = HubSettings.load(tmp_path / "hub.json")
    settings.remember_project("D:/jobs/daily", "daily")
    for i in range(3 * MAX_RECENT - 1):
        settings.remember_project(f"D:/jobs/p{i}", f"id{i}")
        settings.remember_project("D:/jobs/daily", "daily")  # opened every day
    settings.remember_project("D:/jobs/new", "new")  # one root too many
    assert _key("D:/jobs/daily") in settings.project_ids
    assert _key("D:/jobs/p0") not in settings.project_ids
    assert settings.remember_project("E:/archive/daily", "daily") == [_key("D:/jobs/daily")]


def test_ingest_provenance_and_the_latest_version_read_plainly():
    """TM5-155: where Ingest Version took the scene from, and the bar's newer version."""
    from tik_manager5_hub.views.dcc_bar import scene_text
    from tik_manager5_hub.views.details_panel import delivery_text

    body = {"ingested_from": {"path": "/tmp/scene.ma", "host": "ws12", "sha256": "ab" * 32}}
    assert delivery_text(body) == "Ingested from /tmp/scene.ma on ws12 (sha256 abababababab)"
    assert delivery_text({"ingested_from": {}}) == ""
    ctx = {"number": 3, "work_name": "anim_main", "latest_text": "latest is v005 by adam"}
    assert scene_text({"context": ctx})[0] == "anim_main v003, latest is v005 by adam"
    assert scene_text({"context": dict(ctx, latest_text="")})[0] == "anim_main v003"


def test_tracked_inputs_not_in_the_scene_read_as_such():
    """TM5-175: an input recorded through Tik Manager whose stamp is gone is kept and said."""
    from tik_manager5_hub.views.dependencies_dialog import closure_texts, file_list, node_texts
    from tik_manager5_hub.views.inventory_dialog import how_text

    assert how_text({"mode": "import", "in_scene": False}) == "Not found in scene (tracked)"
    assert how_text({"mode": "import", "in_scene": None}) == "Import"
    node = {"kind": "publish_version", "number": 2, "live_number": 2, "in_scene": False}
    node.update(work_name="model_Model_main", category="Model")
    assert node_texts(node, "up")[4] == "live, not found in scene"
    record = {"work_name": "rig_Rig_main", "category": "Rig", "number": 1, "path": "Hero"}
    record.update(out_of_date=True, live_number=3, deleted=True, cycle=True, via=["a", "b"])
    assert closure_texts(record, 2) == [
        "rig_Rig_main (Rig)",
        "Hero",
        "v001",
        "2",
        "behind v003, deleted, in a cycle, used by 2 of these",
    ]
    unsafe = {"work_name": "w", "number": 4, "unsafe": True}
    assert closure_texts(unsafe, 1)[2:] == ["work v004", "1", "unprotected work version"]
    closure = {
        "root": {"files": [{"abs_path": "/p/a.ma"}]},
        "files": [{"abs_path": "/p/b.abc"}, {"abs_path": "/p/a.ma"}, {"abs_path": ""}],
    }
    assert file_list(closure) == ["/p/a.ma", "/p/b.abc"]


def test_the_inventory_keeps_a_tracked_input_the_scene_lost(qtbot):
    """An input with no stamp left is listed; only Remove acts on it, Update All skips it."""
    from types import SimpleNamespace

    from PySide6.QtWidgets import QPushButton

    from tik_manager5_hub.views.inventory_dialog import InventoryDialog

    calls = []

    class Background:
        def run(self, fetch, done, failed):
            done(fetch())

    def call(method, **params):
        calls.append((method, params))
        return {"ok": True, "message": "No longer tracked.", "inputs": []}

    dialog = InventoryDialog(SimpleNamespace(call=call, dcc={}), Background())
    qtbot.addWidget(dialog)
    lost = {
        "publish_version_id": "pv-lost",
        "label": "model_Model_main (Model)",
        "known": True,
        "number": 1,
        "nodes": [],
        "out_of_date": True,
        "live_number": 2,
        "in_scene": False,
        "versions": [{"id": "pv-lost", "number": 1}, {"id": "pv-new", "number": 2}],
    }
    dialog.show_inventory({"inputs": [lost], "updates": 0})
    assert dialog.header.text() == (
        "This scene uses 0 publish versions; 1 tracked but not found in it"
    )
    assert dialog.table.item(0, 1).text() == "Not found in scene (tracked)"
    assert "no stamp" in dialog.table.item(0, 0).toolTip()
    assert not dialog.update_all.isEnabled()
    assert not dialog.findChild(QPushButton, "update:pv-lost").isEnabled()
    assert not dialog.findChild(QPushButton, "select:pv-lost").isEnabled()
    remove = dialog.findChild(QPushButton, "remove:pv-lost")
    assert remove.isEnabled()
    remove.click()
    assert calls[0] == ("dcc.remove_input", {"publish_version_id": "pv-lost"})


def test_open_by_names_the_person_not_their_id():
    """In a studio project presence notes carry the person's id: the works list and the
    version badges show their name (they showed the id)."""
    from tik_manager5_hub.views.display import open_by_text, set_author_names

    person = "01900000-0000-7e9e-8960-d11b09d8df84"
    set_author_names({person: "Mary King"})
    try:
        assert open_by_text([{"name": person}, {"name": "leo"}]) == "Open by Mary King +1"
    finally:
        set_author_names({})
    assert open_by_text([{"user": "leo"}]) == "Open by leo"


def test_a_works_creator_shows_by_name():
    """The works list showed a studio project's person id under the version count."""
    from tik_manager5_hub.views.display import set_author_names
    from tik_manager5_hub.views.works_panel import creator_text

    person = "01900000-0000-7e9e-8960-d11b09d8df84"
    set_author_names({person: "Mary King"})
    try:
        assert creator_text({"created_by": person}) == "Mary King"
    finally:
        set_author_names({})
    assert creator_text({"created_by": "leo"}) == "leo" and creator_text({}) == ""


def test_only_a_real_fork_is_called_one():
    """Every Increment records the version it came from: the details called each one "a
    fork". Only a version saved from an older one than the one before it is."""
    from tik_manager5_hub.views.details_panel import origin_text

    numbers = {"a": 1, "b": 2, "c": 3}
    assert origin_text({"derived_from": "b"}, 3, numbers) == ""  # a plain increment
    assert origin_text({"derived_from": "a"}, 3, numbers) == "Saved from v001 (a fork)."
    assert origin_text({"derived_from": "gone"}, 3, numbers) == (
        "Saved from another version (a fork)."
    )
    assert origin_text({"from_publish_version": "p", "derived_from": "b"}, 3, numbers) == (
        "Saved from a publish version (Work from Publish)."
    )
    assert origin_text({}, 1, numbers) == ""


def test_the_inventory_refresh_waits_for_a_running_scene_call(qtbot):
    """Refresh stayed clickable during an update: its answer re-enabled every row button
    while the DCC was still updating."""
    from types import SimpleNamespace

    from PySide6.QtWidgets import QPushButton

    from tik_manager5_hub.views.inventory_dialog import InventoryDialog

    jobs = []

    class Background:
        def run(self, fetch, done, failed):
            jobs.append((fetch, done))

    stale = {
        "publish_version_id": "pv",
        "label": "model_Model_main (Model)",
        "known": True,
        "number": 1,
        "nodes": ["model_GRP"],
        "out_of_date": True,
        "live_number": 2,
        "versions": [{"id": "pv", "number": 1}, {"id": "pv2", "number": 2}],
    }
    answer = {"ok": True, "message": "Updated.", "inputs": [stale], "updates": 1}
    dialog = InventoryDialog(SimpleNamespace(call=lambda method, **p: answer, dcc={}), Background())
    qtbot.addWidget(dialog)
    dialog.show_inventory({"inputs": [stale], "updates": 1})
    assert dialog.refresh_button.isEnabled()
    dialog.findChild(QPushButton, "update:pv").click()
    assert not dialog.refresh_button.isEnabled() and not dialog.update_all.isEnabled()
    pending = len(jobs)
    dialog.refresh_button.click()
    assert len(jobs) == pending  # no second scene call starts
    while jobs:
        fetch, done = jobs.pop(0)
        done(fetch())
    assert dialog.refresh_button.isEnabled()


def test_work_rows_keep_open_by_short_and_the_rest_in_the_tooltip():
    """Work rows are one line (initials of who has it open, the version count); the DCC,
    creator, every open-by name and the publish state are in the tooltip."""
    from tik_manager5_hub.views.display import open_by_initials, set_author_names
    from tik_manager5_hub.views.works_panel import work_published, work_tip

    person = "01900000-0000-7e9e-8960-d11b09d8df84"
    set_author_names({person: "Mary King"})
    try:
        people = [{"name": person}, {"name": "leo"}]
        assert open_by_initials(people) == "MK +1"
        work = {
            "label": "hero_Model_main",
            "dcc": "maya",
            "version_count": 2,
            "created_by": person,
            "open_by": people,
        }
        tip = work_tip(work)
    finally:
        set_author_names({})
    assert open_by_initials([]) == ""
    assert not work_published(work)
    assert "2 versions" in tip and "created by Mary King" in tip
    assert "Open by Mary King, leo" in tip and tip.endswith("ever published from this work.")
    assert "Published." in work_tip({**work, "publish_id": "p1", "open_by": []})


def test_import_publish_takes_the_element_the_dcc_can_when_the_entry_is_not():
    """Right-click Reference / double-click on a Trigger rig publish in Maya: its entry
    is the session (.tr), which Maya cannot take, so the rig (.mb) goes in."""
    from types import SimpleNamespace

    from tik_manager5_hub.actions import DccActions

    asked = []
    window = SimpleNamespace(
        api=SimpleNamespace(dcc={"name": "maya"}),
        settings=SimpleNamespace(ingestors={}),
        ingestors=[
            {
                "name": "source",
                "roles": ["source"],
                "extensions": [".ma", ".mb"],
                "modes": ["import", "reference"],
            }
        ],
        ingest_element=lambda version, element, ingestor, mode: asked.append(
            (element["role"] if element else None, ingestor, mode)
        ),
    )
    source = {"role": "source", "path": "face_Rig_rig_v003.tr", "entry": True}
    rig = {"role": "rig", "path": "face_Rig_rig_v003.mb"}
    extras = {"role": "rig_extras", "path": "rig_extras", "bundled": True, "pieces": {}}
    version = {"folder": "/p/publish/v003", "elements": [source, extras, rig]}
    DccActions.import_publish(window, version, reference=True)
    assert asked == [("rig", None, "reference")]
    # A Maya scene entry stays the entry.
    scene = dict(source, path="hero.mb")
    DccActions.import_publish(window, dict(version, elements=[rig, scene]), reference=False)
    assert asked[-1] == ("source", None, "import")


def test_tabs_are_the_themes_background_not_black(qtbot):
    """On the Qt the installers ship (6.8) an unstyled tab pane drew pure black."""
    from PySide6.QtWidgets import QApplication, QDialog, QTabWidget, QTreeWidget, QVBoxLayout

    from tik_manager5_hub import theme

    app = QApplication.instance()
    before = app.styleSheet(), app.palette()
    try:
        for name, palette in (("light", theme.LIGHT), ("dark", theme.DARK)):
            theme.apply_theme(app, name)
            dialog = QDialog()
            qtbot.addWidget(dialog)
            tabs = QTabWidget()
            tabs.addTab(QTreeWidget(), "Uses")
            QVBoxLayout(dialog).addWidget(tabs)
            dialog.resize(300, 200)
            dialog.show()
            shown = dialog.grab().toImage().pixelColor(150, 150).name()
            assert shown.upper() == palette.background
    finally:
        app.setStyleSheet(before[0])
        app.setPalette(before[1])


STORE_ALIAS = (
    r"C:\Users\artist\AppData\Local\Microsoft\WindowsApps"
    r"\BlenderFoundation.Blender_ppwjx1n5r4v9t\blender-launcher.exe"
)


def test_blender_from_the_microsoft_store_is_found_with_its_version():
    """Its path names no version (and holds digits that are none): the package does."""
    import fnmatch

    from tik_manager5_hub.dccs import version_in_path

    usual = r"C:\Program Files\Blender Foundation\Blender 4.2\blender.exe"

    def resolver(present, configured=None):
        return DccResolver(
            configured,
            platform="win32",
            env=lambda name: r"C:\Program Files" if name == "ProgramFiles" else None,
            drives=[],
            exists=lambda path: path in present or path == STORE_ALIAS,
            globber=lambda pattern: [path for path in present if fnmatch.fnmatch(path, pattern)],
            store=lambda dcc: [(STORE_ALIAS, "5.3")] if dcc == "blender" else [],
        )

    both = resolver([usual])
    assert both.installed("blender") == [usual, STORE_ALIAS]
    assert both.version_of(STORE_ALIAS, "blender") == "5.3"
    assert both.version_of(usual, "blender") == "4.2"
    assert version_in_path(STORE_ALIAS) == ""
    assert both.resolve("blender").path == STORE_ALIAS  # the newest
    assert both.resolve("blender", "5.3.1").path == STORE_ALIAS
    assert both.resolve("blender", "4.2.0").path == usual
    assert both.resolve("blender", pinned="<5").path == usual
    assert both.resolve("blender", pinned=">=5.3").path == STORE_ALIAS
    assert resolver([]).resolve("blender", "4.2.0") is None  # another major version
    set_by_hand = resolver([], {"blender": STORE_ALIAS})
    assert set_by_hand.resolve("blender", pinned=">=5").source == "settings"
    assert set_by_hand.resolve("blender", pinned="<5") is None
