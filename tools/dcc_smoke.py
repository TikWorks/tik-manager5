"""Smoke-test a DCC integration inside the real DCC, with no hub and no window.

Runs the artist's whole loop through ``tik_bridge.session.Session`` and the DCC's real
handler: Save New Work, Increment Version, Publish (every validator and extract the DCC
ships), then a new work that imports and references every published element, the scene
inventory, a save that records the inputs, and reopening the first work version.

Run it with the DCC's own batch Python, from the checkout::

    blender -b --factory-startup --python tools/dcc_smoke.py
    hython tools/dcc_smoke.py
    Nuke15.1 -t tools/dcc_smoke.py
    3dsmaxbatch tools/dcc_smoke.py
    mayapy tools/dcc_smoke.py
    c4dpy tools/dcc_smoke.py

c4dpy asks for a license login, so in Cinema 4D run it from the Script Manager instead;
it then leaves Cinema 4D open.

The DCC is found from the modules its Python has. Each step prints a ``SMOKE`` line; the
last line is ``SMOKE_RESULT {json}``. The test project is left in a temporary folder
(``TIK_SMOKE_ROOT`` chooses another) so its files can be looked at. Exit code 0 when every
step passed.

Python 3.9 syntax: it runs inside DCCs.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _folder in ("src", "bridge"):
    if os.path.join(HERE, _folder) not in sys.path:
        sys.path.insert(0, os.path.join(HERE, _folder))

RESULTS = []


def say(*parts):
    print("SMOKE: " + " ".join(str(p) for p in parts))
    sys.stdout.flush()


def step(name, ok, message="", details=()):
    RESULTS.append({"step": name, "ok": bool(ok), "message": str(message)})
    say("[%s] %s: %s" % ("PASS" if ok else "FAIL", name, message))
    for line in details or ():
        say("      " + str(line))


def show(name, result):
    step(name, result.ok, result.message, result.details)
    if not result.ok and result.error is not None:
        traceback.print_exception(type(result.error), result.error, result.error.__traceback__)
    return result


# -- each DCC's scene ------------------------------------------------------------------


def _blender_new(populate):
    import bpy

    bpy.ops.wm.read_factory_settings(use_empty=not populate)
    if populate:
        bpy.ops.mesh.primitive_uv_sphere_add(location=(2, 0, 0))
        ball = bpy.context.active_object
        ball.name = "ball"
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, 10
        ball.location.z = 0
        ball.keyframe_insert("location", frame=1)
        ball.location.z = 5
        ball.keyframe_insert("location", frame=10)


def _blender_touch(x):
    import bpy

    bpy.data.objects["ball"].location.x = x


def _houdini_new(populate):
    import hou

    hou.hipFile.clear(suppress_save_prompt=True)
    if populate:
        geo = hou.node("/obj").createNode("geo", "ball")
        sphere = geo.createNode("sphere")
        sphere.setDisplayFlag(True)
        sphere.setRenderFlag(True)
        hou.playbar.setFrameRange(1, 10)
        ty = geo.parm("ty")
        for frame, value in ((1, 0.0), (10, 5.0)):
            key = hou.Keyframe()
            key.setFrame(frame)
            key.setValue(value)
            ty.setKeyframe(key)


def _houdini_touch(x):
    import hou

    hou.node("/obj/ball").parm("tx").set(x)


def _nuke_new(populate):
    import nuke

    nuke.scriptClear()
    if populate:
        root = nuke.root()
        root["first_frame"].setValue(1)
        root["last_frame"].setValue(10)
        bars = nuke.createNode("ColorBars", inpanel=False)
        write = nuke.createNode("Write", inpanel=False)
        write.setInput(0, bars)
        # Renders beside the script, inside the project (the Write Paths validator's rule).
        write["file"].setValue("[file dirname [value root.name]]/render/smoke.####.exr")


def _nuke_touch(x):
    import nuke

    nuke.createNode("Blur", inpanel=False)["size"].setValue(x)


def _max_new(populate):
    from pymxs import runtime as rt

    rt.resetMaxFile(rt.Name("noPrompt"))
    if populate:
        rt.execute(
            'b = box name:"crate"; s = sphere name:"ball" pos:[30,0,0]; '
            "animationRange = interval 1 10; "
            "with animate on (at time 10 s.pos.z = 50)"
        )


def _max_touch(x):
    from pymxs import runtime as rt

    rt.execute("$ball.pos.x = %d" % (x * 100))


def _maya_new(populate):
    from maya import cmds

    cmds.file(new=True, force=True)
    if populate:
        cmds.polyCube(name="crate")
        cmds.polySphere(name="ball")
        cmds.setKeyframe("ball", attribute="translateY", time=1, value=0.0)
        cmds.setKeyframe("ball", attribute="translateY", time=10, value=5.0)
        cmds.playbackOptions(minTime=1, maxTime=10, animationStartTime=1, animationEndTime=10)


def _maya_touch(x):
    from maya import cmds

    cmds.setAttr("ball.translateX", x)


def _c4d_new(populate):
    import c4d

    doc = c4d.documents.BaseDocument()
    c4d.documents.InsertBaseDocument(doc)
    c4d.documents.SetActiveDocument(doc)
    if populate:
        fps = doc.GetFps()
        crate = c4d.BaseObject(c4d.Ocube)
        crate.SetName("crate")
        doc.InsertObject(crate)
        ball = c4d.BaseObject(c4d.Osphere)
        ball.SetName("ball")
        doc.InsertObject(ball)
        doc.SetMinTime(c4d.BaseTime(1, fps))
        doc.SetMaxTime(c4d.BaseTime(10, fps))
        doc.SetLoopMinTime(c4d.BaseTime(1, fps))
        doc.SetLoopMaxTime(c4d.BaseTime(10, fps))
        track = c4d.CTrack(
            ball,
            c4d.DescID(
                c4d.DescLevel(c4d.ID_BASEOBJECT_POSITION, c4d.DTYPE_VECTOR, 0),
                c4d.DescLevel(c4d.VECTOR_Y, c4d.DTYPE_REAL, 0),
            ),
        )
        ball.InsertTrackSorted(track)
        curve = track.GetCurve()
        for frame, value in ((1, 0.0), (10, 50.0)):
            key = curve.AddKey(c4d.BaseTime(frame, fps))["key"]
            key.SetValue(curve, value)
    c4d.EventAdd()


def _c4d_touch(x):
    import c4d

    ball = c4d.documents.GetActiveDocument().SearchObject("ball")
    ball.SetRelPos(c4d.Vector(x * 100, 0, 0))
    ball.Message(c4d.MSG_UPDATE)
    c4d.documents.GetActiveDocument().SetChanged()  # Python edits do not mark it changed


DCCS = (
    # (handler name, module that proves we are in it, new scene, change the scene)
    ("blender", "bpy", _blender_new, _blender_touch),
    ("houdini", "hou", _houdini_new, _houdini_touch),
    ("nuke", "nuke", _nuke_new, _nuke_touch),
    ("3dsmax", "pymxs", _max_new, _max_touch),
    ("maya", "maya.cmds", _maya_new, _maya_touch),
    ("cinema4d", "c4d", _c4d_new, _c4d_touch),
)


def which_dcc():
    import importlib

    for name, module, new, touch in DCCS:
        try:
            importlib.import_module(module)
        except Exception:
            continue
        return name, new, touch
    raise SystemExit(
        "dcc_smoke: run me inside a DCC (Blender, Houdini, Nuke, 3ds Max, Maya, Cinema 4D)"
    )


# -- the loop --------------------------------------------------------------------------


def run():
    from tik_bridge.batch import start_dcc
    from tik_bridge.handlers import handler_for
    from tik_bridge.session import Session, open_engine

    dcc, new_scene, touch = which_dcc()
    stop = start_dcc(dcc)
    root = os.environ.get("TIK_SMOKE_ROOT") or tempfile.mkdtemp(prefix="tik_smoke_%s_" % dcc)
    say("dcc:", dcc, "| python:", sys.version.split()[0], "| project:", root)
    try:
        engine = open_engine(root, user="smoke")
        project = engine.create_project("Smoke")
        seq = engine.create_subproject(project.id, "SEQ01", "sequence")
        shot = engine.create_subproject(seq.id, "SH010", "shot")
        task = engine.create_task(shot.id, "anim", ["Animation"])
        (category,) = engine.children(task.id, "category")
        engine.set_setting("categories", "Animation", {"type": "shot"})

        handler = handler_for(dcc)
        say("handler:", type(handler).__name__, "| dcc version:", handler.get_dcc_version())
        session = Session(engine, handler, launcher=lambda a, e: None, hub_finder=lambda: None)

        new_scene(True)
        show("save new work", session.new_work(category.id, "main", notes="first"))
        first = session.context()
        say("scene:", handler.current_scene())
        touch(3)
        show("increment version", session.increment_version("second"))
        say("scene:", handler.current_scene())

        result = show("publish", session.publish("smoke publish"))
        for entry in session.progress or []:
            if entry.get("state") != "running":
                say(
                    "   %-10s %-14s %-8s %s"
                    % (
                        entry.get("kind"),
                        entry.get("plugin"),
                        entry.get("state"),
                        entry.get("message") or "",
                    )
                )
        published = result.publish_version
        if published is None:
            return
        step(
            "publish came from the saved v002",
            "from work version v002." in result.message,
            "no needless work versions" if "v003" not in result.message else result.message,
        )
        touch(4)
        again = show("publish an unsaved change", session.publish("smoke publish 2"))
        step(
            "unsaved change saved first",
            again.ok and "unsaved changes" in again.message,
            again.message,
        )
        elements = published.body.get("elements") or []
        for element in elements:
            path = os.path.join(root, element.get("path", ""))
            if os.path.isdir(path):  # a bundle: one file per piece
                size = sum(
                    os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(path) for f in fs
                )
            else:
                size = os.path.getsize(path) if os.path.exists(path) else None
            step(
                "element %s on disk" % element.get("role"),
                bool(size),
                "%s (%s bytes)" % (element.get("path"), size),
            )

        new_scene(False)
        show("save new work for ingest", session.new_work(category.id, "layout", notes="ingest"))
        say("ingestors:", [i.get("name") for i in session.ingestors()])
        for element in elements:
            role = element.get("role") or element.get("path")
            for mode in ("import", "reference"):
                res = session.ingest(published.id, mode=mode, element=role)
                if not res.ok and "can %s" % mode in res.message:
                    say("   (no %s for %s: %s)" % (mode, role, res.message))
                    continue
                show("%s %s" % (mode, role), res)
        inventory = session.inventory()
        step(
            "inventory",
            bool(inventory),
            "%d entr%s" % (len(inventory), "y" if len(inventory) == 1 else "ies"),
            [
                "%s v%s %s %s nodes=%d"
                % (e["label"], e["number"], e["mode"], e["role"], len(e["nodes"]))
                for e in inventory
            ],
        )
        show("save after ingest", session.save("after ingest"))
        inputs = engine.tracked_inputs(session.context().work_version_id)
        step(
            "inputs tracked", bool(inputs), "%d input(s) tracked for the work version" % len(inputs)
        )

        show(
            "open first work version", session.open_work_version(first.work_version_id, force=True)
        )
        reopened = session.context()
        step(
            "reopened scene is v001",
            reopened is not None and reopened.work_version_id == first.work_version_id,
            handler.current_scene(),
        )
    except Exception as exc:
        traceback.print_exc()
        step("crashed", False, "%s: %s" % (type(exc).__name__, exc))
    finally:
        try:
            stop()
        except Exception:
            pass


def main():
    run()
    failed = [r for r in RESULTS if not r["ok"]]
    print("SMOKE_RESULT " + json.dumps({"ok": not failed, "failed": failed, "steps": len(RESULTS)}))
    sys.stdout.flush()
    return 0 if not failed else 1


if __name__ == "__main__":
    code = main()
    if "bpy" in sys.modules:  # blender -b --python: Blender goes on unless told
        import bpy

        bpy.ops.wm.quit_blender()
    if "c4d" in sys.modules and "c4dpy" not in os.path.basename(sys.executable).lower():
        code = None  # Cinema 4D's Script Manager: leave Cinema 4D open
    if code is not None:
        sys.exit(code)
