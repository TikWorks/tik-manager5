"""The documentation cannot drift from the code (TM5-163): the generated reference pages
match what ``tools/gen_reference.py`` writes now, and the guides' links lead somewhere."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"


def _generator():
    spec = importlib.util.spec_from_file_location(
        "gen_reference", ROOT / "tools" / "gen_reference.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_committed_reference_is_what_the_code_says():
    stale = _generator().stale(DOCS / "reference")
    assert not stale, f"run python tools/gen_reference.py: {stale} out of date"


def test_the_reference_covers_every_sidecar_method_and_command():
    from tik_manager5.cli import build_parser
    from tik_manager5.sidecar.api import REGISTRY

    methods = (DOCS / "reference" / "sidecar-methods.md").read_text(encoding="utf-8")
    assert [name for name in REGISTRY if f"### `{name}`" not in methods] == []
    cli = (DOCS / "reference" / "cli.md").read_text(encoding="utf-8")
    (commands,) = [a for a in build_parser()._actions if hasattr(a, "_choices_actions")]
    assert [name for name in commands.choices if f"## `tik {name}`" not in cli] == []
    assert "### `tik studio check`" in cli and "`--dry-run`" in cli


def test_the_check_mode_finds_a_stale_page(tmp_path):
    generator = _generator()
    assert set(generator.stale(tmp_path)) == {"cli.md", "sidecar-methods.md"}
    assert generator.main(["--out", str(tmp_path)]) == 0
    assert generator.main(["--out", str(tmp_path), "--check"]) == 0
    page = tmp_path / "cli.md"
    page.write_text(page.read_text(encoding="utf-8") + "edited by hand\n", encoding="utf-8")
    assert generator.main(["--out", str(tmp_path), "--check"]) == 1


LINK = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")


def _pages():
    """The pages of the site: what docs/conf.py leaves out is not one."""
    skip = {"superpowers", "examples", "_build", "api"}
    return [
        page for page in sorted(DOCS.rglob("*.md")) if page.relative_to(DOCS).parts[0] not in skip
    ]


def test_the_links_lead_to_files_that_exist():
    """Pictures too. Links into the API are to pages the site's own build makes."""
    broken = []
    for page in _pages():
        for target in LINK.findall(page.read_text(encoding="utf-8")):
            if "://" in target or target.startswith("mailto:") or "../api/" in target:
                continue
            linked = page.parent / target
            if not linked.exists() and not linked.with_suffix(".md").exists():
                broken.append(f"{page.relative_to(ROOT)} -> {target}")
    assert broken == []


def test_every_page_is_in_a_menu():
    """A page that no toctree names cannot be found from the site's side bar."""
    listed = {DOCS / "index.md"}
    for page in _pages():
        text = page.read_text(encoding="utf-8")
        for block in re.findall(r"```\{toctree\}(.*?)```", text, re.S):
            for line in block.splitlines():
                entry = re.sub(r".*<(.*)>", r"\1", line.strip())
                # Windows cannot resolve a wildcard; ``glob`` below covers those folders.
                if entry and not entry.startswith(":") and "*" not in entry:
                    listed.add((page.parent / entry).resolve().with_suffix(".md"))
    glob = {"decisions", "design"}  # their index pages list what is in the folder
    lost = [p for p in _pages() if p not in listed and p.relative_to(DOCS).parts[0] not in glob]
    assert [str(p.relative_to(DOCS)) for p in lost] == []


def test_every_picture_is_used():
    text = "\n".join(p.read_text(encoding="utf-8") for p in [*_pages(), ROOT / "README.md"])
    pictures = [p for p in (DOCS / "images").rglob("*.webp")]
    assert [p.name for p in pictures if p.name not in text] == []
    drawings = {p.name.rsplit("-", 1)[0] for p in (DOCS / "images" / "diagrams").glob("*.svg")}
    assert [name for name in sorted(drawings) if f"{{tik-diagram}} {name}\n" not in text] == []
