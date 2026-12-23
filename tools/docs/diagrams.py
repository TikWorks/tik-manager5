"""Draw the documentation's diagrams: one light and one dark SVG each, from this file.

    python tools/docs/diagrams.py            # rewrite docs/source/images/diagrams/*.svg

Standard library only. A diagram is a function that places boxes, arrows and words on a
``Sheet``; the same words and shapes are written once per theme. Text that would not fit its
box stops the script, so a longer label never spills over.
"""

from __future__ import annotations

from html import escape
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "docs" / "source" / "images" / "diagrams"
FONT = "Inter, 'Segoe UI', 'Helvetica Neue', Arial, sans-serif"

THEMES = {
    "light": {
        "text": "#1f2328",
        "muted": "#5c6570",
        "line": "#9aa3ad",
        "plain": ("#ffffff", "#c9d0d7", "#1f2328"),
        "soft": ("#f3f5f7", "#dde2e7", "#1f2328"),
        "work": ("#fff1e2", "#e8862a", "#5f3000"),
        "publish": ("#e2f6fb", "#1295b5", "#06414f"),
        "good": ("#e6f6ea", "#3c9a56", "#134a24"),
        "accent": ("#ff8000", "#ff8000", "#1a1005"),
    },
    "dark": {
        "text": "#ececec",
        "muted": "#a3a8ad",
        "line": "#747a80",
        "plain": ("#262626", "#4a4a4a", "#ececec"),
        "soft": ("#202020", "#383838", "#ececec"),
        "work": ("#3a2816", "#d9761c", "#ffd9b0"),
        "publish": ("#12323a", "#1fb0d3", "#c4f0fb"),
        "good": ("#19331f", "#46a862", "#c8efd2"),
        "accent": ("#ff8000", "#ff8000", "#1a1005"),
    },
}


class Sheet:
    """One diagram in one theme."""

    def __init__(self, width: int, height: int, theme: str, title: str):
        self.width, self.height, self.colours, self.title = width, height, THEMES[theme], title
        self.parts: list[str] = []

    def words(self, x, y, text, size=13, anchor="start", weight=400, tone="text") -> None:
        colour = self.colours[tone] if tone in ("text", "muted") else self.colours[tone][2]
        if tone in ("work", "publish", "good") and weight == 500:  # a coloured label on the page
            colour = self.colours[tone][1]
        self.parts.append(
            f'<text x="{x}" y="{y}" font-size="{size}" text-anchor="{anchor}" '
            f'font-weight="{weight}" fill="{colour}">{escape(text)}</text>'
        )

    def box(self, x, y, w, h, title="", *lines, tone="plain", size=14, dash=False, left=False):
        """A rounded box with a title and smaller lines, centred (or from the ``left``)."""
        fill, edge, ink = self.colours[tone]
        dashes = ' stroke-dasharray="5 4"' if dash else ""
        self.parts.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="7" fill="{fill}" '
            f'stroke="{edge}" stroke-width="1.4"{dashes}/>'
        )
        if not title:
            return
        for text, points in [(title, size), *((line, 11.5) for line in lines)]:
            if len(text) * points * 0.52 > w - 10:
                raise SystemExit(f"{self.title}: '{text}' does not fit its {w} px box")
        height = size + 16 * len(lines)
        at = y + (h - height) / 2 + size - 2
        anchor, cx = ("start", x + 14) if left else ("middle", x + w / 2)
        for i, text in enumerate((title, *lines)):
            points, weight = (size, 600) if i == 0 else (11.5, 400)
            self.parts.append(
                f'<text x="{cx}" y="{at + 16.5 * i + (1 if i else 0):.1f}" font-size="{points}" '
                f'text-anchor="{anchor}" font-weight="{weight}" fill="{ink}"'
                f"{'' if i == 0 else ' opacity=' + chr(34) + '.86' + chr(34)}>{escape(text)}</text>"
            )

    def group(self, x, y, w, h, title) -> None:
        self.box(x, y, w, h, tone="soft")
        self.words(x + 14, y + 22, title, 12, weight=600, tone="muted")

    def arrow(self, *points, label="", at=None, tone=None, dash=False, both=False) -> None:
        """A line through ``points`` (x, y) with a head at its end; ``at`` places the label."""
        colour = self.colours[tone][1] if tone else self.colours["line"]
        path = "M" + " L".join(f"{x} {y}" for x, y in points)
        extra = ' stroke-dasharray="5 4"' if dash else ""
        self.parts.append(
            f'<path d="{path}" fill="none" stroke="{colour}" stroke-width="1.8" '
            f'stroke-linejoin="round"{extra}/>'
        )
        ends = [(points[-2], points[-1])] + ([(points[1], points[0])] if both else [])
        for (ax, ay), (bx, by) in ends:
            dx, dy = (bx > ax) - (bx < ax), (by > ay) - (by < ay)
            if dx and dy:
                raise SystemExit(f"{self.title}: an arrow must end straight")
            wing = (
                f"M{bx - 7 * dx - 5 * dy} {by - 7 * dy - 5 * dx} L{bx + dx} {by + dy} "
                f"L{bx - 7 * dx + 5 * dy} {by - 7 * dy + 5 * dx} Z"
            )
            self.parts.append(f'<path d="{wing}" fill="{colour}"/>')
        if label:
            x, y = at or ((points[0][0] + points[-1][0]) / 2, points[0][1] - 8)
            self.words(x, y, label, 11.5, "middle", tone="muted")

    def write(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.width} {self.height}" '
            f'width="{self.width}" height="{self.height}" font-family="{FONT}" role="img">\n'
            f"<title>{escape(self.title)}</title>\n" + "\n".join(self.parts) + "\n</svg>\n"
        )
        path.write_text(text, encoding="utf-8", newline="\n")


# The diagrams --------------------------------------------------------------------------------


def hierarchy(s: Sheet) -> None:
    rows = [
        ("Project", "The Lighthouse", "one show, one folder", "plain"),
        ("Subproject", "Assets / Characters", "folders, as many levels as you like", "plain"),
        ("Task", "Bolt", "what you work on, and who is on it", "plain"),
        ("Category", "Model", "the kind of work", "plain"),
        ("Work", "Bolt_Model", "one scene and its history", "work"),
    ]
    for i, (name, example, meaning, tone) in enumerate(rows):
        x, y = 10 + i * 34, 10 + i * 58
        s.box(x, y, 250, 44, name, example, tone=tone, left=True)
        s.words(x + 266, y + 27, meaning, 12.5, tone="muted")
        if i:
            s.arrow((x - 17, y - 14), (x - 17, y + 22), (x - 2, y + 22))
    y = 330
    s.arrow((163, 286), (163, y + 24), (178, y + 24), tone="work")
    for i in range(4):
        s.box(180 + i * 66, y, 58, 46, f"v00{i + 1}", tone="work", size=13)
    s.words(452, y + 21, "Work versions", 13, weight=600)
    s.words(452, y + 38, "every save is a new one", 12, tone="muted")
    s.arrow((163, y + 24), (163, y + 92), (178, y + 92), tone="publish")
    for i in range(2):
        s.box(180 + i * 66, y + 68, 58, 46, f"v00{i + 1}", tone="publish", size=13)
    s.words(320, y + 89, "Publish versions", 13, weight=600)
    s.words(320, y + 106, "what other people load", 12, tone="muted")


#: Ways to lay out the same character: (kind, depth, name), then a file each one makes.
LAYOUTS = {
    "asset-task": (
        [
            ("subproject", 0, "Assets"),
            ("subproject", 1, "Characters"),
            ("task", 2, "Bolt"),
            ("category", 3, "Model"),
            ("category", 3, "Rig"),
        ],
        "Bolt_Model_v001.mb",
    ),
    "variants": (
        [
            ("subproject", 0, "Characters"),
            ("subproject", 1, "Bolt"),
            ("task", 2, "main"),
            ("category", 3, "Model"),
            ("category", 3, "Rig"),
            ("task", 2, "damaged"),
            ("category", 3, "Model"),
            ("category", 3, "Rig"),
        ],
        "damaged_Model_v001.mb",
    ),
    "disciplines": (
        [
            ("subproject", 0, "Characters"),
            ("subproject", 1, "Bolt"),
            ("task", 2, "modeling"),
            ("category", 3, "Model"),
            ("task", 2, "rigging"),
            ("category", 3, "Rig"),
        ],
        "modeling_Model_v001.mb",
    ),
    "one-task": (
        [
            ("subproject", 0, "Tests"),
            ("task", 1, "Bolt"),
            ("category", 2, "Model"),
            ("category", 2, "Rig"),
            ("category", 2, "Animation"),
            ("category", 2, "Comp"),
        ],
        "Bolt_Animation_v001.mb",
    ),
}


def layout(name: str):
    rows, file = LAYOUTS[name]

    def draw(s: Sheet) -> None:
        last: dict[int, int] = {}  # the row a deeper one hangs from
        for i, (kind, depth, text) in enumerate(rows):
            x, y = 8 + depth * 26, 8 + i * 36
            last[depth] = y
            if depth:
                top = last[depth - 1] + 28
                s.arrow((x - 13, top), (x - 13, y + 14), (x - 2, y + 14))
            tone = "good" if kind == "task" else "soft" if kind == "category" else "plain"
            s.box(x, y, 150, 28, text, tone=tone, size=13, left=True)
            s.words(x + 160, y + 18, kind, 12, weight=600 if kind == "task" else 400, tone="muted")
        s.box(8, s.height - 38, s.width - 16, 30, file, tone="work", size=13)

    return draw


def loop(s: Sheet) -> None:
    steps = [
        ("Save", "a new work version", "work"),
        ("Save again", "nothing is overwritten", "work"),
        ("Publish", "checked, then shared", "publish"),
        ("Use", "others load it", "publish"),
    ]
    for i, (name, text, tone) in enumerate(steps):
        x = 10 + i * 186
        s.box(x, 24, 162, 62, name, text, tone=tone, size=15)
        if i:
            s.arrow((x - 24, 55), (x - 3, 55))
    s.arrow((649, 86), (649, 126), (277, 126), (277, 89), dash=True)
    s.words(
        463, 146, "someone needs a change: keep working, publish again", 12, "middle", tone="muted"
    )


def one_hub(s: Sheet) -> None:
    for i, name in enumerate(("Maya", "Houdini", "Nuke", "Blender", "Photoshop")):
        s.box(10 + i * 122, 10, 108, 40, name)
        s.arrow((64 + i * 122, 50), (64 + i * 122, 92), both=True)
    s.words(690, 35, "and 9 more", 13, "middle", tone="muted")
    s.box(
        10,
        94,
        740,
        58,
        "The hub",
        "one window, the same everywhere: on its own, or attached to your DCC",
        tone="accent",
        size=16,
    )
    s.arrow((380, 152), (380, 190), both=True)
    s.group(10, 192, 740, 96, "Your project folder, on any drive, server or synced folder")
    for i, (name, text) in enumerate(
        (
            ("Your scenes", "as normal files"),
            ("Publishes", "as normal files"),
            (".tik", "who, when, why, from what"),
        )
    ):
        s.box(24 + i * 242, 228, 228, 48, name, text)


def publish(s: Sheet) -> None:
    steps = [
        ("Check", ("validators look", "for problems"), "plain"),
        ("Fix", ("one click, or", "ignore with reason"), "plain"),
        ("Extract", ("source, Alembic,", "USD, FBX..."), "plain"),
        ("Record", ("v003, who, notes,", "made from what"), "publish"),
        ("Live", ("others see it", "is newer"), "publish"),
    ]
    for i, (name, lines, tone) in enumerate(steps):
        x = 10 + i * 150
        s.box(x, 12, 134, 78, name, *lines, tone=tone, size=15)
        if i:
            s.arrow((x - 16, 51), (x - 3, 51))
    s.words(152, 118, "Stops here if something is wrong.", 12, "middle", tone="muted")
    s.words(602, 118, "Never changes again.", 12, "middle", tone="muted")
    s.arrow((377, 90), (377, 108), dash=True)
    s.words(377, 126, "A failure leaves no half publish.", 12, "middle", tone="muted")


def review(s: Sheet) -> None:
    steps = [
        ("Send to Review", ("the artist, from", "the DCC or the hub"), "work"),
        ("To review", ("the reviewer's list,", "by day"), "plain"),
        ("Review window", ("look, draw,", "write notes"), "plain"),
        ("Approve", ("the version", "is approved"), "good"),
    ]
    for i, (name, lines, tone) in enumerate(steps):
        x = 10 + i * 186
        s.box(x, 12, 162, 78, name, *lines, tone=tone, size=15)
        if i:
            s.arrow((x - 24, 51), (x - 3, 51))
    s.arrow((463, 90), (463, 132), (91, 132), (91, 93), dash=True)
    s.words(
        277, 152, "Retake: the notes go back, the next version answers them", 12, "middle",
        tone="muted",
    )  # fmt: skip


def pointers(s: Sheet) -> None:
    for i in range(5):
        s.box(150 + i * 120, 66, 96, 50, f"v00{i + 1}", tone="publish", size=15)
    s.words(10, 88, "Publish versions", 13, weight=600)
    s.words(10, 106, "never change", 12, tone="muted")
    s.box(618, 8, 120, 30, "LIVE", tone="good", size=13)
    s.arrow((678, 38), (678, 63), tone="good")
    s.words(606, 28, "moves with every publish", 12, "end", tone="muted")
    s.box(378, 146, 120, 30, "PROMOTED", tone="work", size=13)
    s.arrow((438, 146), (438, 119), tone="work")
    s.words(510, 166, "moves when a supervisor says so", 12, tone="muted")


def dependencies(s: Sheet) -> None:
    s.box(10, 10, 150, 50, "Bolt model", "v002", tone="publish")
    s.box(210, 10, 150, 50, "Bolt rig", "v003", tone="publish")
    s.box(10, 110, 150, 50, "Lighthouse model", "v001", tone="publish")
    s.box(410, 60, 150, 50, "SH0010 animation", "v002", tone="publish")
    s.box(600, 60, 150, 50, "SH0010 lighting", "your scene", tone="work")
    s.arrow((160, 35), (207, 35))
    s.arrow((360, 35), (385, 35), (385, 78), (407, 78))
    s.arrow((160, 135), (385, 135), (385, 94), (407, 94))
    s.arrow((560, 85), (597, 85))
    s.arrow((160, 148), (675, 148), (675, 113))
    s.words(
        380,
        186,
        "Every arrow is recorded by itself, when you import or reference.",
        12.5,
        "middle",
        tone="muted",
    )


def studio(s: Sheet) -> None:
    s.group(10, 10, 300, 176, "Studio folder (one per studio)")
    for i, (name, text) in enumerate(
        (
            ("People and roles", "who may do what"),
            ("Settings", "the defaults of every project"),
            ("Templates, plugins", "shared by every project"),
        )
    ):
        s.box(24, 42 + i * 47, 272, 41, name, text, size=13)
    s.arrow((310, 98), (407, 98), label="shared by", at=(358, 90))
    s.group(410, 10, 340, 176, "Projects")
    for i, name in enumerate(("The Lighthouse", "Harbour Lights", "Night Ferry")):
        s.box(424, 42 + i * 47, 312, 41, name, "its own settings on top", size=13)


def settings_layers(s: Sheet) -> None:
    rows = [
        ("Built in", "what Tik Manager ships", "soft"),
        ("Studio", "every project of the studio", "plain"),
        ("Project", "this show", "plain"),
        ("Category", "Model, Animation, Comp...", "plain"),
        ("You, in the Publish window", "this one publish", "work"),
    ]
    for i, (name, text, tone) in enumerate(rows):
        s.box(40 + i * 40, 218 - i * 50, 330, 42, name, text, tone=tone, left=True)
    s.arrow((590, 256), (590, 20), tone="work")
    s.words(606, 36, "wins", 13, weight=600)
    s.words(606, 250, "used when nothing", 12, tone="muted")
    s.words(606, 266, "above says otherwise", 12, tone="muted")


def local_work(s: Sheet) -> None:
    s.group(10, 10, 280, 130, "Your computer")
    s.box(24, 44, 252, 38, "v007, v008, v009", tone="work", size=13)
    s.box(24, 90, 252, 38, "a copy of what you opened", size=13)
    s.group(470, 10, 280, 130, "The project folder")
    s.box(484, 44, 252, 38, "v009", tone="work", size=13)
    s.box(484, 90, 252, 38, "publishes", tone="publish", size=13)
    s.arrow((290, 63), (467, 63), label="Send to Studio", tone="work")
    s.arrow((470, 109), (293, 109), label="Make Available Locally")
    s.words(
        380,
        168,
        "Everyone still sees v007 and v008 in the list, marked as only on your computer.",
        12.5,
        "middle",
        tone="muted",
    )


def relay(s: Sheet) -> None:
    s.box(10, 14, 170, 50, "John saves", tone="work")
    s.box(10, 118, 170, 50, "Jane saves", tone="work")
    s.box(300, 54, 170, 74, "Relay", "last number: 7", tone="accent", size=16)
    s.arrow((180, 39), (240, 39), (240, 76), (297, 76), label="next?", at=(212, 30))
    s.arrow((180, 143), (240, 143), (240, 106), (297, 106), label="next?", at=(212, 160))
    s.arrow((470, 76), (530, 76), (530, 39), (577, 39))
    s.arrow((470, 106), (530, 106), (530, 143), (577, 143))
    s.box(580, 14, 170, 50, "John gets v006", tone="good")
    s.box(580, 118, 170, 50, "Jane gets v007", tone="good")
    s.words(
        380,
        196,
        "Only numbers pass through the relay. Files keep travelling through the synced folder.",
        12.5,
        "middle",
        tone="muted",
    )


def gateway(s: Sheet) -> None:
    s.box(10, 30, 150, 60, "Freelancer", "only their own tasks", tone="work")
    s.box(230, 30, 140, 60, "Gateway", "sign-in, log", tone="accent")
    s.group(440, 8, 310, 170, "The studio")
    s.box(454, 38, 282, 40, "Project folder", size=13)
    s.box(454, 86, 134, 40, "Inbox", tone="plain", size=13)
    s.box(602, 86, 134, 40, "Accepted", tone="publish", size=13)
    s.arrow((160, 60), (227, 60), label="HTTPS", both=True)
    s.arrow((370, 58), (451, 58), label="saves", both=True)
    s.arrow((300, 90), (300, 106), (451, 106), label="publishes", at=(376, 122))
    s.arrow((588, 106), (599, 106))
    s.words(595, 152, "someone checks it before it goes live", 12, "middle", tone="muted")


def architecture(s: Sheet) -> None:
    s.group(10, 10, 230, 128, "Inside each DCC")
    s.box(24, 42, 202, 38, "Your scene", size=13)
    s.box(24, 90, 202, 38, "tik_bridge", size=13)
    s.box(326, 42, 180, 60, "The hub", "PySide6, its own process", tone="accent")
    s.box(550, 42, 200, 60, "Your tools, tik, farm", "command line, Python")
    s.arrow((240, 72), (323, 72), both=True, label="JSON-RPC")
    s.box(
        130,
        178,
        620,
        56,
        "Engine: tik_manager5",
        "standard library only, Python 3.9 and newer, the same code in every process",
        tone="work",
        size=15,
    )
    s.arrow((170, 138), (170, 175), both=True)
    s.arrow((416, 102), (416, 175), both=True)
    s.arrow((650, 102), (650, 175), both=True)
    s.box(130, 274, 390, 56, "The project folder", "write-once records in .tik, scenes, publishes")
    s.box(550, 274, 200, 56, "Local cache", "SQLite, safe to delete", dash=True)
    s.arrow((325, 234), (325, 271), both=True)
    s.arrow((650, 234), (650, 271), both=True)


def publish_steps(s: Sheet) -> None:
    steps = [
        ("Hooks: pre", "may stop it", "soft"),
        ("Validators", "the scene", "plain"),
        ("Hooks", "before extract", "soft"),
        ("Extractors", "write the files", "plain"),
        ("Validators", "the files", "plain"),
        ("Hooks", "after extract", "soft"),
    ]
    for i, (name, text, tone) in enumerate(steps):
        x = 10 + i * 125
        s.box(x, 16, 113, 54, name, text, tone=tone, size=13)
        if i:
            s.arrow((x - 12, 43), (x - 2, 43))
    s.arrow((691, 70), (691, 98), tone="publish")
    s.box(385, 100, 365, 46, "The publish version is recorded", tone="publish")
    s.arrow((385, 123), (262, 123))
    s.box(
        10, 100, 249, 46, "Hooks: post", "tell the farm, the tracker, a chat", tone="soft", size=13
    )


DIAGRAMS = {
    "hierarchy": (hierarchy, 640, 452, "What a project is made of"),
    "layout-asset-task": (layout("asset-task"), 340, 238, "The asset is the task"),
    "layout-variants": (layout("variants"), 340, 346, "Every variant is a task"),
    "layout-disciplines": (layout("disciplines"), 340, 274, "Every discipline is a task"),
    "layout-one-task": (layout("one-task"), 340, 274, "One task holds everything"),
    "loop": (loop, 740, 156, "Save, publish, use"),
    "one-hub": (one_hub, 760, 298, "One hub for every application"),
    "publish": (publish, 754, 136, "What happens when you publish"),
    "review": (review, 740, 162, "Send, review, approve or retake"),
    "pointers": (pointers, 754, 186, "Live and promoted point at a publish version"),
    "dependencies": (dependencies, 760, 196, "What a shot is made from"),
    "studio": (studio, 760, 196, "A studio and its projects"),
    "settings-layers": (settings_layers, 754, 276, "Which setting wins"),
    "local-work": (local_work, 760, 180, "Working on your own disk"),
    "relay": (relay, 760, 208, "The relay hands out version numbers"),
    "gateway": (gateway, 760, 188, "A freelancer behind the gateway"),
    "architecture": (architecture, 760, 340, "The parts of Tik Manager"),
    "publish-steps": (publish_steps, 760, 156, "The steps of a publish, for plugin writers"),
}


def main() -> int:
    for name, (draw, width, height, title) in DIAGRAMS.items():
        for theme in THEMES:
            sheet = Sheet(width, height, theme, title)
            draw(sheet)
            sheet.write(OUT / f"{name}-{theme}.svg")
    print(f"wrote {len(DIAGRAMS)} diagrams, light and dark, to {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
