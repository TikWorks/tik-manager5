"""Tables the pages take from the code on every build, so they are never out of date.

- ``{tik-settings} SECTION``: every key of a settings section, its default and its help;
- ``{tik-categories}``: the categories a project starts with, their checks and extracts;
- ``{tik-metadata}``: the metadata keys a project knows from the start;
- ``{tik-roles}``: what each role may do;
- ``{tik-plugins} DCC``: the checks, extracts and ingests Tik Manager ships for a DCC;
- ``{tik-diagram} NAME``: a diagram of ``tools/docs/diagrams.py``, light or dark as the page;
- ``{tik-shortcuts}``: the hub's keyboard shortcuts (read from its source, without Qt).
"""

from __future__ import annotations

import ast
import re
import sys
from collections import Counter
from pathlib import Path

from docutils.statemachine import StringList
from sphinx.util.docutils import SphinxDirective

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [p for p in (str(ROOT / "src"), str(ROOT / "bridge")) if p not in sys.path]

YES = "●"


def _plain(text: str) -> str:
    """One table cell: no ticket numbers, no line breaks, no column marks."""
    text = re.sub(r"\s*\((?:TM5-\d+|decision \d+)(?:, [^)]*)?\)", "", text or "")
    text = re.sub(r"\s*\(TM4[^)]*\)", "", text)
    return re.sub(r"\s+", " ", text).replace("|", "\\|").replace("``", "`").strip()


def _table(head: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    return lines + ["| " + " | ".join(row) + " |" for row in rows] + [""]


def _default(value) -> str:
    if value is True or value is False:
        return "on" if value else "off"
    if value in ("", None, [], {}):
        return "empty"
    if isinstance(value, (list, tuple)):
        return "`" + " x ".join(str(v) for v in value) + "`"
    return f"`{value}`"


def settings_table(section: str) -> list[str]:
    from tik_manager5.core.settings import SECTIONS

    rows = []
    for key in SECTIONS[section].keys:
        text = _plain(key.help)
        if key.choices:
            text += (" " if text else "") + "Choices: " + ", ".join(f"`{c}`" for c in key.choices)
        if key.dccs:
            text += (" " if text else "") + f"({', '.join(d.title() for d in key.dccs)} only)"
        rows.append([f"**{_plain(key.label)}**<br>`{key.key}`", _default(key.default), text])
    return _table(["Setting", "Default", "What it does"], rows)


def categories_table(_argument: str = "") -> list[str]:
    from tik_manager5.core.settings import default_categories

    catalog = _catalog()

    def label(kind: str, name: str) -> str:
        """What most DCCs call it: a source is a Source Scene, though Mari says Mri Backup."""
        found = Counter(p["label"] for p in catalog if (p["kind"], p["name"]) == (kind, name))
        return found.most_common(1)[0][0] if found else name.replace("_", " ").title()

    def names(kind: str, values) -> str:
        return ", ".join(label(kind, v) for v in values or ()) or "none"

    rows = [
        [
            f"**{name}**",
            {"asset": "assets", "shot": "shots"}.get(c["type"], "any task"),
            names("validator", c.get("validations")),
            names("extractor", c.get("extracts")),
        ]
        for name, c in default_categories().items()
    ]
    return _table(["Category", "For", "Checks", "Extracts"], rows)


def metadata_table(_argument: str = "") -> list[str]:
    from tik_manager5.core.settings import default_metadata_definitions

    rows = [
        [f"`{name}`", d["type"], _default(d.get("default"))]
        for name, d in default_metadata_definitions().items()
    ]
    return _table(["Key", "Type", "Starts as"], rows)


#: What the roles table asks, in an artist's words, and the capability that answers it.
_RIGHTS = (
    ("See the project", "read_meta"),
    ("Save work versions", "write_work_versions"),
    ("Publish", "publish"),
    ("Create subprojects and tasks", "create_structure"),
    ("Assign people, mark tasks done", "assign"),
    ("Promote, set the live version", "promote"),
    ("Delete other people's work", "delete"),
    ("Change settings", "manage_settings"),
    ("Manage people", "manage_access"),
)


def roles_table(_argument: str = "") -> list[str]:
    from tik_manager5.engine.auth import CAPABILITIES
    from tik_manager5.engine.roles import PRESETS

    names = ("observer", "artist", "lead", "supervisor", "admin", "owner")
    unknown = [c for _, c in _RIGHTS if c not in CAPABILITIES]
    if unknown:
        raise ValueError(f"the roles table asks for capabilities that are gone: {unknown}")
    rows = [
        [text] + [YES if cap in PRESETS[n].capabilities else "" for n in names]
        for text, cap in _RIGHTS
    ]
    rows.append(["Make admins and owners"] + [YES if n == "owner" else "" for n in names])
    return _table(["May"] + [PRESETS[n].label for n in names], rows)


def _catalog() -> list[dict]:
    from tik_manager5.plugins.overview import plugin_overview  # what `tik plugins list` prints

    return plugin_overview(None, None, entry_points=False)["plugins"]


def plugins_table(dcc: str) -> list[str]:
    kinds = (("validator", "Checks"), ("extractor", "Extracts"), ("ingestor", "Ingests"))
    out: list[str] = []
    mine = [p for p in _catalog() if p["scope"] == "builtin" and dcc in p["dccs"]]
    for kind, title in kinds:
        rows = [
            [f"**{_plain(p['label'])}**", _plain(p["description"])]
            for p in mine
            if p["kind"] == kind
        ]
        if rows:
            out += _table([title, "What it does"], rows)
    return out or ["Tik Manager ships no plugins of its own here.", ""]


def shortcuts_table(_argument: str = "") -> list[str]:
    source = ROOT / "hub" / "tik_manager5_hub" / "shortcuts.py"
    fields = ("id", "text", "run", "shortcut", "when", "group")
    rows: dict[str, list[list[str]]] = {}
    for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
        if not (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Command"):
            continue
        given = dict(zip(fields, node.args, strict=False))
        given.update({k.arg: k.value for k in node.keywords})
        command = {k: ast.literal_eval(v) for k, v in given.items() if k in fields}
        if command.get("shortcut"):
            keys = command["shortcut"].replace("Return", "Enter")
            shown = "+".join(f"{{kbd}}`{k}`" for k in keys.split("+"))
            text = command["text"].rstrip(".")
            rows.setdefault(command.get("group", "General"), []).append([shown, text])
    out: list[str] = []
    for group, lines in rows.items():
        out += [f"**{group}**", "", *_table(["Keys", "What it does"], lines)]
    return out


TABLES = {
    "tik-settings": settings_table,
    "tik-categories": categories_table,
    "tik-metadata": metadata_table,
    "tik-roles": roles_table,
    "tik-plugins": plugins_table,
    "tik-shortcuts": shortcuts_table,
}


class CodeTable(SphinxDirective):
    """Write one of ``TABLES`` as Markdown and let the page's own parser read it."""

    optional_arguments = 1

    def run(self):
        lines = TABLES[self.name](*self.arguments)
        return self.parse_text_to_nodes(StringList(lines, source=self.name))


class Diagram(SphinxDirective):
    """The light and the dark drawing of one diagram; the theme shows the one that fits."""

    required_arguments = 1

    def run(self):
        name = self.arguments[0]
        drawing = ROOT / "docs" / "source" / "images" / "diagrams" / f"{name}-light.svg"
        title = re.search("<title>(.*?)</title>", drawing.read_text(encoding="utf-8")).group(1)
        lines = []
        for theme in ("light", "dark"):
            lines += [
                f"```{{image}} /images/diagrams/{name}-{theme}.svg",
                f":alt: {title}",
                f":class: only-{theme} diagram",
                "```",
                "",
            ]
        return self.parse_text_to_nodes(StringList(lines, source=name))


def tidy_docstring(app, what, name, obj, options, lines):
    """Read our docstrings, which borrow from Markdown, as the reStructuredText autoapi wants."""
    lines[:] = _literal_blocks(lines)
    first = next((i for i, line in enumerate(lines) if line.strip()), None)
    # The summary is the first line only: do not cut a ``name`` that wraps in two.
    while first is not None and lines[first].count("``") % 2 and first + 1 < len(lines):
        lines[first] += " " + lines.pop(first + 1).strip()


def _literal_blocks(lines: list[str]) -> list[str]:
    """Fences, indented commands and tables that overflow their columns, kept as typed."""
    out: list[str] = []
    rest = list(lines)
    while rest:
        line = rest.pop(0)
        before = next((text for text in reversed(out) if text.strip()), "")
        if line.strip().startswith("```"):
            block = _until(rest, lambda text: text.strip() == "```")[:-1]
        elif re.match(r"\s*=+(  +=+)+\s*$", line):
            block = [line, *_table_rows(rest)]
            if not _overflows(block):
                out += block
                continue
        elif (
            re.match(r" {4}\S", line)
            and out
            and not out[-1].strip()
            and before[:1] not in ("", " ", "-", "*", ".")
            and not before.endswith("::")
        ):
            block = [line]
            while rest and (not rest[0].strip() or rest[0].startswith("    ")):
                block.append(rest.pop(0))
        else:
            line = re.sub(r"(?<![`:\w])`([^`<>]+)`(?![`_])", r"``\1``", line)
            out.append(re.sub(r"(?<![\w`])(``(?=\S)[^`]+``)(?=\w)", r"\1\\ ", line))
            continue
        out += ["", "::", "", *("    " + text for text in block), ""]
    return out


def _until(rest: list[str], last) -> list[str]:
    block = []
    while rest:
        block.append(rest.pop(0))
        if last(block[-1]):
            break
    return block


def _table_rows(rest: list[str]) -> list[str]:
    """The table's lines after its top rule: the header, the rule, the rows, the rule."""

    def rule(text: str) -> bool:
        return text.strip().startswith("==")

    return _until(rest, rule) + _until(rest, rule)


def _overflows(table: list[str]) -> bool:
    gaps = [m.span() for m in re.finditer(r"(?<==) +(?==)", table[0])]
    return any(row[a:b].strip() for row in table[1:] for a, b in gaps)


def setup(app):
    app.connect("autodoc-process-docstring", tidy_docstring)
    app.add_directive("tik-diagram", Diagram)
    for name in TABLES:
        app.add_directive(name, CodeTable)
    return {"version": "1", "parallel_read_safe": True, "parallel_write_safe": True}
