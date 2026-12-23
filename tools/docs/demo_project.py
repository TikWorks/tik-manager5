"""Build "The Lighthouse", the demo project and studio the documentation's screenshots show.

    python tools/docs/demo_project.py FOLDER

Writes ``FOLDER/studio``, ``FOLDER/projects/The_Lighthouse`` and ``FOLDER/user`` (settings,
cache and hub settings of its own, so nothing on this computer is touched) and prints the
environment to run the hub or a DCC with as JSON. You are Jane Doe, the lead.

The scene files are small stand-ins; every record, version and pointer is made by the engine.
The previews of the versions in review are short movies when ffmpeg is installed, and single
pictures without it.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
ART = HERE / "demo"
for _part in ("src", "bridge", "hub"):
    if str(REPO / _part) not in sys.path:
        sys.path.insert(0, str(REPO / _part))

SHOW = "The Lighthouse"
FORMATS = {
    "maya": (".mb", "2027"),
    "blender": (".blend", "4.2"),
    "houdini": (".hip", "20.5"),
    "nuke": (".nk", "15.1"),
    "substance": (".spp", "11.0"),
}
#: Bytes per published file type, so the sizes read as they would in production.
SIZES = {".mb": 2_400_000, ".abc": 5_100_000, ".fbx": 1_300_000, ".usdc": 900_000}


def environment(folder: Path) -> dict[str, str]:
    """The variables that point Tik Manager at the demo, and away from your own settings."""
    user = folder / "user"
    return {
        "TIK_USER_SETTINGS": str(user / "settings.json"),
        "TIK_INSTALL_DEFAULTS": str(user / "defaults.json"),
        "TIK_CACHE_DIR": str(user / "cache"),
        "TIK_LOG_DIR": str(user / "logs"),
        "TIK_USER_TEMPLATES": str(user / "templates"),
        "TIK_LOCAL_FILES": str(user / "local"),
        "TIK_SECRET_STORE": "file",
        "XDG_CONFIG_HOME": str(user / "config"),
    }


class Clock:
    """Dates the records over the last two weeks instead of all at this minute."""

    def __init__(self) -> None:
        self.now = datetime.now(timezone.utc).replace(hour=8, minute=12) - timedelta(days=13)

    def __call__(self) -> str:
        self.now += timedelta(seconds=41)
        return self.now.isoformat(timespec="milliseconds").replace("+00:00", "Z")

    def later(self, hours: float) -> None:
        self.now = min(
            self.now + timedelta(hours=hours), datetime.now(timezone.utc) - timedelta(minutes=50)
        )


class Scene:
    """Stands in for a DCC: writes a small scene file and a rendered picture as thumbnail."""

    def __init__(self, dcc: str, picture: str):
        self.name, self.picture = dcc, picture
        ext, self._version = FORMATS[dcc]
        self.formats = [ext]

    def version(self) -> str:
        return self._version

    def save_as(self, path: str) -> str:
        Path(path).write_bytes(f"{self.name} scene\n".encode() * 40_000)
        return path

    def save(self, path: str | None = None) -> None:
        if path:
            self.save_as(path)

    def thumbnail(self, path: str, width: int, height: int) -> str | None:
        shutil.copyfile(ART / f"{self.picture}.jpg", path)
        return path

    def read_input_stamps(self) -> list[str]:
        return []


def _preview(who, version, picture: str, frames: int = 48) -> None:
    """A preview of ``version``, recorded as Create Preview records one: a slow push in on
    ``picture``, or the picture alone where there is no ffmpeg."""
    where = Path(who.new_preview_folder(version.id))
    where.mkdir(parents=True, exist_ok=True)
    art, ffmpeg = ART / f"{picture}.jpg", shutil.which("ffmpeg")
    if ffmpeg:
        path = where / "shotCam.mp4"
        push_in = f"scale=2560:1440,zoompan=z='1+0.002*on':d={frames}:s=1280x720:fps=24"
        made = [ffmpeg, "-y", "-loglevel", "error", "-loop", "1", "-i", str(art), "-vf", push_in]
        made += ["-frames:v", str(frames), "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)]
        subprocess.run(made, check=True)
    else:
        path = where / "shotCam.jpg"
        shutil.copyfile(art, path)
    settings = {"start_frame": 1001, "end_frame": 1000 + frames, "resolution": [1280, 720]}
    who.record_preview(version.id, where, [("review", path)], label="shotCam", settings=settings)


def _extract(name: str, files: dict[str, str]):
    """An extract step: ``{role: extension}`` files of a believable size."""

    def run(directory: Path):
        out = []
        for role, ext in files.items():
            path = Path(directory) / f"{name}_{role}{ext}"
            path.write_bytes(os.urandom(4096) * (SIZES.get(ext, 600_000) // 4096))
            out.append((role, path))
        return out

    return run


def build(folder: Path) -> dict[str, str]:
    folder = folder.resolve()
    env = environment(folder)
    os.environ.update(env)
    os.environ.pop("TIK_STUDIO", None)
    for part in ("studio", "projects", "user"):
        (folder / part).mkdir(parents=True, exist_ok=True)

    from tik_manager5 import cli
    from tik_manager5.core import records
    from tik_manager5.engine import Engine, Principal, identity
    from tik_manager5.engine.settings import UserSettings
    from tik_manager5.engine.studios import open_studio
    from tik_manager5.store.fs import store as fs_store

    clock = Clock()
    records.utc_now = fs_store.utc_now = clock
    me = identity.os_login()

    def tik(*args) -> None:
        with contextlib.redirect_stdout(sys.stderr):
            if cli.main([str(a) for a in args]):
                raise SystemExit(f"tik {' '.join(map(str, args))} failed")

    studio = folder / "studio"
    tik("studio", "init", studio, "--name", "Northlight Studio")
    UserSettings.load().set("general", "studio_folder", str(studio))
    tik("people", "rename", me, "Jane Doe")
    for name, login, role in (
        ("John Smith", "jsmith", "artist"),
        ("Alex Brown", "abrown", "artist"),
        ("Sam Taylor", "staylor", "lead"),
        ("Robin Clark", "rclark", "observer"),
    ):
        tik("people", "add", name, "--login", login)
        tik("access", "grant", name, role)

    root = folder / "projects" / "The_Lighthouse"
    root.mkdir()

    def session(login: str, host: str):
        """An engine as the person with ``login``, on their own workstation."""
        known = open_studio(studio, Principal(me), host)
        who = identity.resolve(known, login=login, host=host)
        return Engine.open(root, who.principal, host=host)

    jane = session(me, "WS-01")
    project = jane.create_project(SHOW)
    for key, value in (
        ("fps", 24.0),
        ("resolution", [1920, 1080]),
        ("start_frame", 1001),
        ("end_frame", 1100),
    ):
        jane.set_metadata(project.id, key, value)

    john, alex, sam = (
        session("jsmith", "WS-02"),
        session("abrown", "WS-03"),
        session("staylor", "WS-04"),
    )
    tasks: dict[str, str] = {}

    def subproject(parent, name, kind):
        return jane.create_subproject(parent.id, name, kind)

    def task(parent, path, categories, people=(), status=None):
        made = jane.create_task(parent.id, path.rsplit("/", 1)[-1], categories)
        tasks[path] = made.id
        if people:
            jane.assign([made.id], [p.principal.id for p in people])
        if status:
            jane.set_task_status([made.id], status)

    # An asset or a shot is a task here, and its disciplines are the task's categories. It is
    # one way of several (docs/source/user_guide/structure.md).
    assets = subproject(project, "Assets", "global")
    characters = subproject(assets, "Characters", "global")
    props = subproject(assets, "Props", "global")
    sets = subproject(assets, "Environments", "global")
    shots = subproject(project, "Shots", "global")
    seq = subproject(shots, "SQ010", "sequence")
    jane.set_metadata(assets.id, "mode", "asset")
    jane.set_metadata(shots.id, "mode", "shot")

    task(characters, "Bolt", ["Model", "LookDev", "Rig"], [john, sam], "review")
    task(props, "Boat", ["Model"], [john])
    task(props, "Lantern", ["Model", "LookDev"], [john, jane], "in_progress")
    task(sets, "Lighthouse", ["Model", "LookDev"], [jane, john], "done")
    task(seq, "SH0010", ["Layout", "Animation", "Lighting"], [alex, jane], "in_progress")
    task(seq, "SH0020", ["Layout", "Animation", "Lighting"], [alex, jane], "in_progress")
    task(seq, "SH0030", ["Layout", "Animation", "Lighting"], [jane])
    jane.set_metadata(tasks["SH0020"], "end_frame", 1148)

    def work(who, task_path, category, name, dcc, versions, derived=()):
        """A work and its versions: ``(notes, picture)`` each."""
        for engine in (jane, john, alex, sam):
            engine.refresh()  # each sees what the others wrote
        parent = next(
            c for c in who.children(tasks[task_path], "category") if c.body["name"] == category
        )
        made = who.create_work(parent.id, name, dcc)
        saved = []
        for notes, picture in versions:
            clock.later(5)
            saved.append(
                who.new_work_version(made.id, Scene(dcc, picture), notes, ingested=derived)
            )
        return made, saved

    _, model = work(
        john, "Bolt", "Model", "", "maya",
        [
            ("Blocked in the proportions", "robot_blockout"),
            ("Primary forms, visor and ears", "robot_model"),
            ("Boots and hands, cleaner topology", "robot_model"),
            ("UVs laid out, ready to publish", "robot_model"),
        ],
    )  # fmt: skip
    files = {"source": ".mb", "alembic": ".abc", "fbx": ".fbx", "usd": ".usdc"}
    john.publish(model[1].id, _extract("Bolt", files), "alembic", notes="For the rig's first pass")
    model_2 = john.publish(
        model[3].id, _extract("Bolt", files), "alembic", notes="Final topology and UVs"
    )
    jane.promote_publish_version(model_2.id, "Approved in dailies")
    work(john, "Bolt", "Model", "visor_alt", "blender", [("A wider visor", "robot_model")])

    _, look = work(
        jane, "Bolt", "LookDev", "", "maya",
        [("Base colours", "robot_lookdev"), ("Worn paint, warmer brass", "robot_lookdev")],
        derived=[model_2.id],
    )  # fmt: skip
    look_1 = jane.publish(
        look[1].id, _extract("Bolt", {"source": ".mb", "usd": ".usdc"}), "usd",
        notes="First look for lighting", inputs=[model_2.id],
    )  # fmt: skip
    work(
        jane, "Bolt", "LookDev", "textures", "substance",
        [("Smart material on the body", "robot_lookdev")],
    )  # fmt: skip
    _, rig = work(
        sam, "Bolt", "Rig", "", "maya",
        [("Joints and controls", "robot_rig"), ("Head and visor controls", "robot_rig")],
        derived=[model_2.id],
    )  # fmt: skip
    rig_1 = sam.publish(
        rig[1].id, _extract("Bolt", {"source": ".mb"}), "source", notes="Ready for animation",
        inputs=[model_2.id],
    )  # fmt: skip

    _, lamp = work(
        john, "Lantern", "Model", "", "maya",
        [("Shape from the concept", "lantern_model"), ("Handle and glass", "lantern_model")],
    )  # fmt: skip
    lamp_1 = john.publish(lamp[0].id, _extract("Lantern", files), "alembic", notes="Stand-in")
    _, lamp_look = work(
        john, "Lantern", "LookDev", "", "blender",
        [("Brass and flame", "lantern_lookdev")],
    )  # fmt: skip
    _, boat = work(john, "Boat", "Model", "", "maya", [("First shape", "boat_model")])
    _, tower_model = work(
        john, "Lighthouse", "Model", "", "maya",
        [("Tower and gallery", "lighthouse_model"), ("Door and windows", "lighthouse_model")],
    )  # fmt: skip
    john.publish(tower_model[1].id, _extract("Lighthouse", files), "alembic", notes="For lookdev")
    _, tower_look = work(
        jane, "Lighthouse", "LookDev", "", "maya",
        [("Red and white bands", "lighthouse_lookdev")],
    )  # fmt: skip
    tower_1 = jane.publish(
        tower_look[0].id, _extract("Lighthouse", {"source": ".mb", "usd": ".usdc"}), "usd",
        notes="Approved paint",
    )  # fmt: skip

    shot_inputs = [rig_1.id, tower_1.id]
    work(
        alex, "SH0010", "Layout", "", "maya",
        [("Camera and staging", "sh0010_anim")], derived=shot_inputs,
    )  # fmt: skip
    anim_work, anim = work(
        alex, "SH0010", "Animation", "", "maya",
        [
            ("Blocking", "sh0010_anim"),
            ("Wave timing, slower turn", "sh0010_anim"),
            ("Splined", "sh0010_anim"),
            ("Dailies notes: hold the wave longer", "sh0010_anim"),
        ],
        derived=shot_inputs,
    )  # fmt: skip
    shot = {"source": ".mb", "alembic": ".abc"}
    alex.publish(anim[2].id, _extract("SH0010", shot), "alembic", notes="For lighting", inputs=shot_inputs)  # fmt: skip  # noqa: E501
    anim_2 = alex.publish(anim[3].id, _extract("SH0010", shot), "alembic", notes="Longer hold", inputs=shot_inputs)  # fmt: skip  # noqa: E501
    light_inputs = [anim_2.id, look_1.id, tower_1.id, lamp_1.id]
    light_work, light_versions = work(
        jane, "SH0010", "Lighting", "", "houdini",
        [("Moonlight and lamp", "sh0010_light"), ("Warmer beam, darker sea", "sh0010_light")],
        derived=light_inputs,
    )  # fmt: skip
    work(
        jane, "SH0010", "Lighting", "precomp", "nuke",
        [("Glow and grain", "sh0010_light")],
    )  # fmt: skip
    look_work, look_at = work(
        alex, "SH0020", "Animation", "", "maya",
        [("Blocking", "sh0020_anim"), ("Looks at the lantern", "sh0020_anim")],
        derived=[rig_1.id, lamp_1.id],
    )  # fmt: skip
    work(jane, "SH0020", "Lighting", "", "houdini", [("Key and fill", "sh0020_light")])
    _, dusk = work(jane, "SH0030", "Lighting", "", "blender", [("Dusk test", "sh0030_light")])

    # A newer lantern after it was used: the shots that read v001 are now "behind".
    clock.later(3)
    john.publish(lamp[1].id, _extract("Lantern", files), "alembic", notes="Final shape")
    alex.open_presence(anim_work.id, anim[-1].id, dcc="maya")

    # Reviews. Two days ago Alex sent SH0020's animation; Jane wrote two notes and asked for a
    # retake. His next version answers both and waits again, with two versions of John's.
    # Jane's own dusk test came back from Sam with a retake: SH0030 shows Retake in her tasks.
    def everyone_reads() -> None:
        for engine in (jane, john, alex, sam):
            engine.refresh()

    def at(days: float = 0.0, hours: float = 0.0) -> None:
        clock.now = max(clock.now, datetime.now(timezone.utc) - timedelta(days=days, hours=hours))

    at(days=2, hours=3)
    _preview(alex, look_at[1], "sh0020_anim")
    first = alex.send_to_review(look_at[1].id, "Second pass on the look to the lantern")
    at(days=2)
    everyone_reads()
    hand = {"id": "s1", "tool": "circle", "colour": "#e5484d", "width": 0.006}
    turn = jane.add_review_note(first.id, "The head turn starts too late", media=0, media_frame=12)
    rail = jane.add_review_note(
        first.id, "Keep this hand on the rail", media=0, media_frame=30,
        strokes=[{**hand, "points": [[0.40, 0.52], [0.52, 0.70]]}],
    )  # fmt: skip
    jane.decide_review(look_at[1].id, "retake", "Nearly there: see the two notes")
    _preview(jane, dusk[0], "sh0030_light")
    early = jane.send_to_review(dusk[0].id, "Dusk test: is it too early in the evening?")
    everyone_reads()
    sam.add_review_note(early.id, "The beam should already be on", media=0, media_frame=0)
    sam.decide_review(dusk[0].id, "retake", "Later in the evening, beam on")
    at(days=1, hours=2)
    everyone_reads()
    _preview(john, boat[0], "boat_model")
    john.send_to_review(boat[0].id, "Is the hull deep enough?")
    at(hours=3)
    look_again = alex.new_work_version(
        look_work.id, Scene("maya", "sh0020_anim"), "Earlier head turn, the hand stays on the rail"
    )
    _preview(alex, look_again, "sh0020_anim")
    alex.send_to_review(look_again.id, "Both notes are in", answered=[turn.id, rail.id])
    at(hours=2)
    _preview(john, lamp_look[0], "lantern_lookdev")
    john.send_to_review(lamp_look[0].id, "Brass and flame, first look")
    _preview(jane, light_versions[1], "sh0010_light")  # hers to send: the Send to Review picture

    config = Path(env["XDG_CONFIG_HOME"]) / "tik"
    config.mkdir(parents=True, exist_ok=True)
    info = {
        "root": str(root),
        "projects": str(folder / "projects"),
        "studio": str(studio),
        "anim_work": anim_work.id,
        "light_work": light_work.id,
        "model_work": model[0].parent_id,
        "lookdev_work": look[0].parent_id,
        "review_work": look_work.id,
        "review_retake": look_at[1].id,
        "review_waiting": look_again.id,
        "characters": characters.id,
        "props": props.id,
        **{f"task:{path}": record_id for path, record_id in tasks.items()},
    }
    (folder / "demo.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    return env


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(json.dumps(build(Path(sys.argv[1])), indent=2))
