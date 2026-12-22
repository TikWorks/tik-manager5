"""The documentation cannot drift from the code (TM5-163): the generated reference pages
match what ``tools/gen_reference.py`` writes now, and the guides' links lead somewhere."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
SITE = DOCS / "source"
GUIDE = SITE / "developers_guide"


def _generator():
    spec = importlib.util.spec_from_file_location(
        "gen_reference", ROOT / "tools" / "gen_reference.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_committed_reference_is_what_the_code_says():
    stale = _generator().stale(GUIDE)
    assert not stale, f"run python tools/gen_reference.py: {stale} out of date"


def test_the_reference_covers_every_sidecar_method_and_command():
    from tik_manager5.cli import build_parser
    from tik_manager5.sidecar.api import REGISTRY

    methods = (GUIDE / "sidecar_methods.md").read_text(encoding="utf-8")
    assert [name for name in REGISTRY if f"### `{name}`" not in methods] == []
    cli = (GUIDE / "cli.md").read_text(encoding="utf-8")
    (commands,) = [a for a in build_parser()._actions if hasattr(a, "_choices_actions")]
    assert [name for name in commands.choices if f"## `tik {name}`" not in cli] == []
    assert "### `tik studio check`" in cli and "`--dry-run`" in cli


def test_the_check_mode_finds_a_stale_page(tmp_path):
    generator = _generator()
    assert set(generator.stale(tmp_path)) == {"cli.md", "sidecar_methods.md"}
    assert generator.main(["--out", str(tmp_path)]) == 0
    assert generator.main(["--out", str(tmp_path), "--check"]) == 0
    page = tmp_path / "cli.md"
    page.write_text(page.read_text(encoding="utf-8") + "edited by hand\n", encoding="utf-8")
    assert generator.main(["--out", str(tmp_path), "--check"]) == 1


LINK = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")


REPO_URL = "https://github.com/TikWorks/tik-manager5/"


def _pages():
    """The pages of the site; ``api`` is what its build writes."""
    return [p for p in sorted(SITE.rglob("*.md")) if p.relative_to(SITE).parts[0] != "api"]


def _notes():
    """The Markdown files beside the site, except the old plans in ``superpowers``."""
    skip = {"source", "superpowers"}
    return [p for p in sorted(DOCS.rglob("*.md")) if p.relative_to(DOCS).parts[0] not in skip]


def test_the_links_lead_to_files_that_exist():
    """Pictures and links to this repository on GitHub too. Links into the API are to pages
    the site's own build makes."""
    broken = []
    for page in [*_pages(), *_notes(), ROOT / "README.md"]:
        for target in LINK.findall(page.read_text(encoding="utf-8")):
            in_repo = re.match(re.escape(REPO_URL) + r"(?:blob|tree)/main/(.+)", target)
            if in_repo:
                linked = ROOT / in_repo[1]
            elif "://" in target or target.startswith("mailto:") or "api/tik_" in target:
                continue
            else:
                linked = SITE / target[1:] if target.startswith("/") else page.parent / target
            if not linked.exists() and not linked.with_suffix(".md").exists():
                broken.append(f"{page.relative_to(ROOT)} -> {target}")
    assert broken == []


def test_every_page_is_in_a_menu():
    """A page that no toctree names cannot be found from the site's side bar."""
    listed = {SITE / "index.md"}
    for page in _pages():
        text = page.read_text(encoding="utf-8")
        for block in re.findall(r"```\{toctree\}(.*?)```", text, re.S):
            for line in block.splitlines():
                entry = line.strip()
                if entry and not entry.startswith(":"):
                    listed.add((page.parent / entry).resolve().with_suffix(".md"))
    assert [str(p.relative_to(SITE)) for p in _pages() if p not in listed] == []


def test_every_picture_is_used():
    text = "\n".join(p.read_text(encoding="utf-8") for p in [*_pages(), ROOT / "README.md"])
    pictures = list((SITE / "images").rglob("*.webp")) + list((SITE / "images").rglob("*.png"))
    drawings = {p.name.rsplit("-", 1)[0] for p in (SITE / "images" / "diagrams").glob("*.svg")}
    assert drawings and [p.name for p in pictures if p.name not in text] == []
    assert [name for name in sorted(drawings) if f"{{tik-diagram}} {name}\n" not in text] == []
