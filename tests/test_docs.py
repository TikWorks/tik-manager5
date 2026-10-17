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


def test_the_guides_links_lead_to_files_that_exist():
    pages = [DOCS / "index.md", *sorted((DOCS / "guide").glob("*.md"))]
    broken = []
    for page in pages:
        for target in LINK.findall(page.read_text(encoding="utf-8")):
            if "://" in target or target.startswith("mailto:"):
                continue
            if not (page.parent / target).exists():
                broken.append(f"{page.relative_to(ROOT)} -> {target}")
    assert broken == []
