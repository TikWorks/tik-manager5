"""Model and render "The Lighthouse", the little film the documentation's screenshots show.

    pip install bpy pillow            # Blender as a Python module, for this script only
    python tools/docs/make_demo_art.py [NAME ...]

Writes the thumbnails to ``tools/docs/demo/*.jpg`` and the robot's model to
``tools/docs/demo/robot.fbx``. ``demo_project.py`` uses what is committed there, so nobody needs
to run this to rebuild the screenshots; run it to change the art.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

OUT = Path(__file__).resolve().parent / "demo"
SIZE = (640, 360)

RED, CREAM, TEAL, BRASS = (
    (0.62, 0.07, 0.05),
    (0.85, 0.78, 0.64),
    (0.03, 0.27, 0.3),
    (0.8, 0.5, 0.16),
)
DARK, GRASS, ROCK, WOOD = (
    (0.03, 0.035, 0.045),
    (0.2, 0.36, 0.08),
    (0.2, 0.18, 0.17),
    (0.3, 0.14, 0.06),
)
CLAY = (0.42, 0.4, 0.38)

_clay = False


def material(name, color, rough=0.5, metal=0.0, glow=0.0):
    if _clay and not glow:
        name, color, rough, metal = "clay", CLAY, 0.65, 0.0
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    if glow:
        b.inputs["Emission Color"].default_value = (*color, 1)
        b.inputs["Emission Strength"].default_value = glow
    return m


def done(mat, bevel=0.0, smooth=True, parent=None, name=None):
    o = bpy.context.object
    o.data.materials.append(mat)
    if name:
        o.name = name
    if bevel:
        mod = o.modifiers.new("Bevel", "BEVEL")
        mod.width, mod.segments = bevel, 4
    if smooth:
        bpy.ops.object.shade_auto_smooth(angle=math.radians(40))
    if parent:
        o.parent = parent
    return o


def box(at, size, mat, bevel=0.03, **kw):
    bpy.ops.mesh.primitive_cube_add(size=1, location=at)
    bpy.context.object.scale = size
    bpy.ops.object.transform_apply(location=False, scale=True)
    return done(mat, bevel, **kw)


def tube(at, r1, r2, depth, mat, rot=(0, 0, 0), bevel=0.0, **kw):
    bpy.ops.mesh.primitive_cone_add(
        vertices=48, radius1=r1, radius2=r2, depth=depth, location=at, rotation=rot
    )
    return done(mat, bevel, **kw)


def ball(at, r, mat, scale=(1, 1, 1), **kw):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=48, ring_count=24, radius=r, location=at)
    bpy.context.object.scale = scale
    return done(mat, **kw)


def ring(at, r, t, mat, rot=(0, 0, 0), **kw):
    bpy.ops.mesh.primitive_torus_add(
        major_radius=r, minor_radius=t, location=at, rotation=rot, major_segments=48
    )
    return done(mat, **kw)


def group(name, at=(0, 0, 0), turn=0.0, scale=1.0):
    e = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(e)
    e.location, e.rotation_euler, e.scale = at, (0, 0, turn), (scale,) * 3
    return e


def robot(at=(0, 0, 0), turn=0.0, scale=1.0, wave=False, look=0.0):
    """Bolt, the keeper: a barrel body, a visor and one antenna."""
    g = group("Bolt", at, turn, scale)
    body, trim = material("body", TEAL, 0.35, 0.3), material("trim", CREAM, 0.45)
    brass, dark = material("brass", BRASS, 0.25, 1.0), material("dark", DARK, 0.15)
    eye = material("eye", (0.35, 0.95, 1.0), glow=5)
    kw = {"parent": g}
    box((0, 0, 1.0), (0.78, 0.6, 0.86), body, 0.16, name="body_geo", **kw)
    box((0, -0.29, 1.02), (0.46, 0.06, 0.42), trim, 0.05, name="chest_geo", **kw)
    tube((-0.1, -0.335, 1.1), 0.06, 0.06, 0.04, brass, (math.pi / 2, 0, 0), name="dial_geo", **kw)
    box((0.1, -0.33, 1.1), (0.12, 0.03, 0.03), dark, 0.01, name="slot_geo", **kw)
    box((0.1, -0.33, 1.02), (0.12, 0.03, 0.03), dark, 0.01, name="slot2_geo", **kw)
    tube((0, 0, 1.48), 0.14, 0.14, 0.14, dark, name="neck_geo", **kw)
    head = group("head_ctl", (0, 0, 1.84), look)
    head.parent = g
    hk = {"parent": head}
    box((0, 0, 0), (0.92, 0.66, 0.62), body, 0.2, name="head_geo", **hk)
    box((0, -0.29, 0.0), (0.72, 0.14, 0.38), dark, 0.1, name="visor_geo", **hk)
    for x in (-0.17, 0.17):
        ball((x, -0.36, 0.01), 0.075, eye, (1, 0.35, 1.25), name="eye_geo", **hk)
        tube(
            (x * 2.9, 0, 0),
            0.13,
            0.13,
            0.12,
            brass,
            (0, math.pi / 2, 0),
            0.02,
            name="ear_geo",
            **hk,
        )
    tube((0.2, 0, 0.45), 0.018, 0.018, 0.34, dark, name="antenna_geo", **hk)
    ball((0.2, 0, 0.64), 0.06, material("lamp", (1, 0.35, 0.08), glow=6), name="tip_geo", **hk)
    for s in (-1, 1):
        ball((s * 0.47, 0, 1.24), 0.14, brass, name="shoulder_geo", **kw)
        up = wave and s == 1
        elbow = Vector((s * 0.74, -0.05, 1.45)) if up else Vector((s * 0.6, -0.04, 0.95))
        hand = Vector((s * 0.82, -0.12, 1.92)) if up else Vector((s * 0.58, -0.22, 0.68))
        for a, b in ((Vector((s * 0.47, 0, 1.24)), elbow), (elbow, hand)):
            d = b - a
            tube(
                (a + b) / 2,
                0.055,
                0.055,
                d.length,
                dark,
                d.to_track_quat("Z", "Y").to_euler(),
                name="arm_geo",
                **kw,
            )
        ball(elbow, 0.08, brass, name="elbow_geo", **kw)
        ball(hand, 0.125, trim, name="hand_geo", **kw)
        tube((s * 0.2, 0, 0.46), 0.075, 0.075, 0.36, dark, name="leg_geo", **kw)
        box((s * 0.2, -0.07, 0.15), (0.3, 0.5, 0.28), trim, 0.09, name="boot_geo", **kw)
    return g


def lantern(at=(0, 0, 0), scale=1.0, lit=True):
    g = group("Lantern", at, 0.4, scale)
    brass, kw = material("brass", BRASS, 0.25, 1.0), {"parent": g}
    tube((0, 0, 0.08), 0.42, 0.38, 0.16, brass, bevel=0.02, **kw)
    tube((0, 0, 1.12), 0.4, 0.12, 0.3, brass, bevel=0.02, **kw)
    ring((0, 0, 1.42), 0.16, 0.025, brass, (math.pi / 2, 0, 0), **kw)
    for i in range(4):
        a = i * math.pi / 2 + math.pi / 4
        tube((0.32 * math.cos(a), 0.32 * math.sin(a), 0.56), 0.025, 0.025, 0.86, brass, **kw)
    ball(
        (0, 0, 0.5),
        0.17,
        material("flame", (1, 0.5, 0.12), glow=9 if lit else 0.4),
        (1, 1, 1.4),
        **kw,
    )
    return g


def lighthouse(at=(0, 0, 0), scale=1.0, lit=True):
    g = group("Lighthouse", at, 0.35, scale)
    red, cream, dark = (
        material("red", RED, 0.45),
        material("cream", CREAM, 0.6),
        material("dark", DARK, 0.3),
    )
    kw, n, h = {"parent": g}, 5, 1.0
    for i in range(n):
        r = 1.0 - 0.1 * i
        tube((0, 0, 0.5 + i * h), r, r - 0.1, h, cream if i % 2 else red, **kw)
    top = n * h
    tube((0, 0, top + 0.06), 0.85, 0.85, 0.12, dark, bevel=0.03, **kw)
    ring((0, 0, top + 0.48), 0.8, 0.025, dark, **kw)
    for i in range(12):
        a = i * math.pi / 6
        tube((0.8 * math.cos(a), 0.8 * math.sin(a), top + 0.3), 0.015, 0.015, 0.4, dark, **kw)
    glow = material("beam", (1, 0.72, 0.3), glow=7 if lit else 0.5)
    tube((0, 0, top + 0.5), 0.36, 0.36, 0.75, glow, **kw)
    for i in range(6):
        a = i * math.pi / 3
        tube((0.4 * math.cos(a), 0.4 * math.sin(a), top + 0.5), 0.02, 0.02, 0.8, dark, **kw)
    tube((0, 0, top + 1.1), 0.56, 0.06, 0.45, red, **kw)
    ball((0, 0, top + 1.36), 0.07, dark, **kw)
    box((0, -0.97, 0.42), (0.4, 0.12, 0.8), material("wood", WOOD, 0.7), 0.04, **kw)
    for z in (2.0, 3.6):
        box((0, -0.93 + 0.1 * z, z), (0.22, 0.12, 0.34), dark, 0.03, **kw)
    return g


def island(at=(0, 0, 0), scale=1.0):
    g = group("Island", at, 0, scale)
    for x, y, z, r, s in (
        (0, 0, -0.75, 2.6, (1.2, 1, 0.42)),
        (1.9, -0.6, -0.8, 1.4, (1.1, 1, 0.5)),
        (-2.1, -0.4, -0.85, 1.3, (1, 1, 0.45)),
        (2.9, -1.4, -0.75, 0.6, (1, 1, 0.8)),
        (-2.9, -1.3, -0.8, 0.55, (1.2, 1, 0.8)),
    ):
        ball((x, y, z), r, material("rock", ROCK, 0.9), s, parent=g)
    ball((0, 0.1, -0.52), 2.35, material("grass", GRASS, 0.9), (1.2, 1, 0.38), parent=g)
    return g


def boat(at=(0, 0, 0), turn=0.0, scale=1.0):
    g = group("Boat", at, turn, scale)
    red, cream, kw = material("red", RED, 0.45), material("cream", CREAM, 0.6), {"parent": g}
    ball((0, 0, 0.1), 1, red, (1.35, 0.55, 0.42), **kw)
    box((0, 0, 0.52), (2.7, 1.2, 0.5), cream, 0.05, **kw).hide_render = True
    ball((0, 0, 0.26), 0.97, material("wood", WOOD, 0.7), (1.3, 0.5, 0.3), **kw)
    box((-0.25, 0, 0.75), (0.7, 0.55, 0.6), cream, 0.06, **kw)
    box((-0.25, 0, 1.08), (0.85, 0.7, 0.08), red, 0.03, **kw)
    box((0.11, 0, 0.82), (0.04, 0.4, 0.25), material("dark", DARK, 0.15), 0.02, **kw)
    tube((-0.45, 0, 1.4), 0.07, 0.07, 0.55, material("dark", DARK, 0.3), **kw)
    return g


def sea(color=(0.02, 0.12, 0.17)):
    bpy.ops.mesh.primitive_grid_add(
        x_subdivisions=260, y_subdivisions=260, size=60, location=(0, 0, -0.62)
    )
    o = done(material("sea", color, 0.12))
    tex = bpy.data.textures.new("waves", "CLOUDS")
    tex.noise_scale = 1.1
    mod = o.modifiers.new("Waves", "DISPLACE")
    mod.texture, mod.strength = tex, 0.3


def moon(at, r):
    ball(at, r, material("moon", (1.0, 0.9, 0.7), glow=1.6))


def reset(clay=False):
    global _clay
    _clay = clay
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene
    s.render.engine, s.cycles.samples = "CYCLES", 40
    s.cycles.use_denoising = True
    s.render.resolution_x, s.render.resolution_y = SIZE
    s.view_settings.view_transform, s.view_settings.look = "AgX", "AgX - Medium High Contrast"
    s.world = bpy.data.worlds.new("w")
    s.world.use_nodes = True


def sky(color, strength=1.0):
    bg = bpy.context.scene.world.node_tree.nodes["Background"]
    bg.inputs[0].default_value, bg.inputs[1].default_value = (*color, 1), strength


def light(at, power, color=(1, 1, 1), size=2.0, to=(0, 0, 1)):
    data = bpy.data.lights.new("l", "AREA")
    data.energy, data.color, data.size = power, color, size
    o = bpy.data.objects.new("l", data)
    o.location = at
    o.rotation_euler = (Vector(to) - Vector(at)).to_track_quat("-Z", "Y").to_euler()
    bpy.context.collection.objects.link(o)


def camera(at, to, lens=50):
    cam = bpy.data.cameras.new("shotCam")
    cam.lens = lens
    o = bpy.data.objects.new("shotCam", cam)
    o.location = at
    o.rotation_euler = (Vector(to) - Vector(at)).to_track_quat("-Z", "Y").to_euler()
    bpy.context.collection.objects.link(o)
    bpy.context.scene.camera = o


def studio(color=(0.32, 0.34, 0.37)):
    """A seamless backdrop with three soft lights."""
    bpy.ops.mesh.primitive_plane_add(size=80, location=(0, 0, 0))
    done(material("backdrop", color, 0.8), smooth=False)
    sky(color, 0.55)
    light((-4, -5, 6), 520, (1, 0.93, 0.85), 3)
    light((5, -3, 3), 200, (0.75, 0.86, 1), 3)
    light((1, 5, 5), 450, (1, 1, 1), 2)


NIGHT, DUSK = (0.012, 0.03, 0.075), (0.42, 0.2, 0.16)


def exterior(mood="night"):
    if mood == "night":
        sky(NIGHT, 1.2)
        light((-12, 6, 12), 2600, (0.55, 0.7, 1), 5, (0, 0, 1))
        moon((-9, 26, 9.5), 1.5)
    else:
        sky(DUSK, 0.9)
        light((12, -4, 6), 3200, (1, 0.6, 0.35), 4, (0, 0, 1))
        light((-10, -10, 8), 600, (0.6, 0.6, 1), 6, (0, 0, 1))
    sea()


# One function per picture ---------------------------------------------------------------------


def robot_model():
    reset(clay=True)
    studio()
    robot(turn=0.45, wave=True)
    camera((0, -7.2, 1.9), (0, 0, 1.25), 62)


def robot_blockout():
    reset(clay=True)
    studio()
    m = material("clay", CLAY)
    box((0, 0, 1.0), (0.8, 0.6, 0.9), m, 0)
    box((0, 0, 1.85), (0.9, 0.66, 0.6), m, 0)
    for s in (-1, 1):
        box((s * 0.58, 0, 0.98), (0.16, 0.16, 0.8), m, 0)
        box((s * 0.2, 0, 0.28), (0.22, 0.4, 0.56), m, 0)
    camera((2.6, -6.6, 2.2), (0, 0, 1.2), 62)


def robot_lookdev():
    reset()
    studio((0.5, 0.42, 0.33))
    robot(turn=0.35, wave=True)
    camera((0, -7.2, 1.7), (0, 0, 1.28), 62)


def robot_rig():
    reset(clay=True)
    studio((0.2, 0.23, 0.28))
    robot(turn=0.3)
    for z, r in ((0.02, 0.75), (1.0, 0.68), (1.48, 0.4), (1.84, 0.72)):
        ring(
            (0, 0, z),
            r,
            0.016,
            material(f"ctl{z}", (1, 0.75, 0.05) if z else (0.2, 1, 0.4), glow=2.5),
        )
    camera((0, -7.2, 2.6), (0, 0, 1.2), 62)


def lantern_lookdev():
    reset()
    studio((0.12, 0.13, 0.16))
    lantern()
    camera((0, -4.6, 1.3), (0, 0, 0.74), 62)


def lantern_model():
    reset(clay=True)
    studio()
    lantern(lit=False)
    camera((0, -4.6, 1.5), (0, 0, 0.74), 62)


def lighthouse_model():
    reset(clay=True)
    studio()
    lighthouse(lit=False)
    camera((0, -19, 4.5), (0, 0, 3.1), 62)


def lighthouse_lookdev():
    reset()
    studio((0.35, 0.5, 0.6))
    lighthouse()
    camera((0, -19, 4.5), (0, 0, 3.1), 62)


def boat_model():
    reset(clay=True)
    studio()
    boat((0, 0, 0.35), 0.5)
    camera((0, -7.5, 2.6), (0, 0, 0.85), 58)


def sh0010_light():
    reset()
    exterior("night")
    island()
    lighthouse((0.2, 0.3, 0.2))
    robot((-1.7, -1.2, 0.18), 0.35, 0.5)
    camera((-2.2, -13, 1.2), (0.6, 0, 2.55), 36)


def sh0010_anim():
    reset(clay=True)
    studio((0.4, 0.42, 0.45))
    island((0, 0, 0.6))
    lighthouse((0.2, 0.3, 0.8), lit=False)
    robot((-1.7, -1.2, 0.8), 0.35, 0.5, wave=True)
    camera((-2.2, -13, 1.8), (0.6, 0, 3.1), 36)


def sh0020_light():
    reset()
    exterior("night")
    island()
    lighthouse((3.2, 3.5, 0))
    robot((-0.4, -1, 0.3), 0.5, wave=False, look=0.25)
    lantern((0.95, -1.2, 0.32), 0.7)
    light((1, -2.4, 1.4), 60, (1, 0.6, 0.25), 0.5, (-0.4, -1, 1.5))
    camera((0.6, -6.3, 1.5), (0.35, 0, 1.55), 42)


def sh0020_anim():
    reset(clay=True)
    studio((0.4, 0.42, 0.45))
    robot((-0.4, -1, 0), 0.5, look=0.25)
    lantern((0.95, -1.2, 0), 0.7, False)
    camera((0.6, -6.3, 1.2), (0.35, 0, 1.25), 42)


def sh0030_light():
    reset()
    exterior("dusk")
    boat((-0.6, 0, -0.75), 0.5, 1.2)
    island((5, 14, 0))
    lighthouse((5, 14.2, 0.2))
    robot((0.5, 0.35, -0.38), 0.6, 0.62, wave=True)
    camera((0.5, -8.5, 1.0), (0.7, 0, 0.95), 40)


def key_art():
    reset()
    exterior("dusk")
    island()
    lighthouse((1.5, 1.2, 0.1))
    robot((-0.9, -1.3, 0.22), 0.4, 0.75, wave=True)
    boat((-5.6, 3, -0.75), 0.3, 0.9)
    camera((-0.4, -11, 1.3), (-0.3, 0, 2.25), 36)


SHOTS = [
    robot_model, robot_blockout, robot_lookdev, robot_rig, lantern_model, lantern_lookdev,
    lighthouse_model, lighthouse_lookdev, boat_model, sh0010_light, sh0010_anim, sh0020_light,
    sh0020_anim, sh0030_light, key_art,
]  # fmt: skip


def save_robot():
    reset()
    robot(wave=True)
    bpy.ops.export_scene.fbx(filepath=str(OUT / "robot.fbx"), use_mesh_modifiers=True)


def main(names):
    OUT.mkdir(exist_ok=True)
    for shot in SHOTS:
        if names and shot.__name__ not in names:
            continue
        shot()
        image = bpy.context.scene.render.image_settings
        image.file_format, image.quality = "JPEG", 88
        bpy.context.scene.render.filepath = str(OUT / f"{shot.__name__}.jpg")
        bpy.ops.render.render(write_still=True)
    if not names or "robot" in names:
        save_robot()


if __name__ == "__main__":
    main(sys.argv[1:])
