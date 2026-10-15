"""Path roots per OS (decision 0014, item 9): ``tik_manager5.core.paths``."""

from __future__ import annotations

import os

import pytest

from tik_manager5.core.paths import RootMap, norm, split_aliases

ROOTS = {
    "windows": "P:/Projects; \\\\server\\projects",
    "linux": ["/mnt/projects", "/net/projects"],
    "darwin": "/Volumes/projects\n",
}


def test_norm_and_split_aliases():
    assert norm("C:\\Projects\\") == "C:/Projects"
    assert norm("C:/") == "C:/"
    assert norm("/") == "/"
    assert split_aliases("a; b;;a\nc") == ["a", "b", "c"]
    assert split_aliases(["x/", "x"]) == ["x"]
    assert split_aliases(None) == []


def test_local_is_the_first_alias_that_exists():
    mounted = RootMap(ROOTS, system="linux", exists=lambda p: p == "/net/projects")
    assert mounted.local == "/net/projects"
    assert RootMap(ROOTS, system="linux", exists=lambda p: False).local == "/mnt/projects"
    assert RootMap(ROOTS, system="linux", override="/home/me/p").local == "/home/me/p"
    assert RootMap({}, system="linux").local is None
    assert not RootMap({})


@pytest.mark.parametrize(
    "path",
    [
        "P:\\Projects\\show\\scene.ma",
        "p:/projects/show/scene.ma",
        "//SERVER/projects/show/scene.ma",
        "/Volumes/projects/show/scene.ma",
        "/mnt/projects/show/scene.ma",
    ],
)
def test_localize_from_any_alias(path):
    roots = RootMap(ROOTS, system="linux", exists=lambda p: False)
    assert roots.localize(path) == "/mnt/projects/show/scene.ma"


def test_localize_leaves_other_paths_alone():
    roots = RootMap(ROOTS, system="windows", exists=lambda p: False)
    assert roots.localize("/opt/elsewhere/a.ma") == "/opt/elsewhere/a.ma"
    assert roots.localize("/mnt/projects") == "P:/Projects"
    # A longer alias wins over its prefix.
    nested = RootMap({"linux": "/mnt/p;/mnt/p/show"}, system="linux", exists=lambda p: False)
    assert nested.split("/mnt/p/show/a.ma") == ("/mnt/p/show", "a.ma")
    # No prefix match inside a name.
    assert nested.split("/mnt/projects/a.ma") is None


def test_relative_through_aliases():
    roots = RootMap(ROOTS, system="linux", exists=lambda p: False)
    root = "/mnt/projects/show"
    assert roots.relative("/mnt/projects/show/a/b.ma", root) == "a/b.ma"
    assert roots.relative("P:\\Projects\\show\\a\\b.ma", root) == "a/b.ma"
    assert roots.relative("//server/projects/show/a/b.ma", "P:/Projects/show") == "a/b.ma"
    assert roots.relative("/mnt/projects/other/b.ma", root) is None
    assert RootMap().relative("/x/y/z.ma", "/x") == "y/z.ma"
    assert RootMap().relative("/elsewhere/z.ma", "/x") is None


def test_relative_resolves_links(tmp_path):
    real = tmp_path / "real"
    (real / "a").mkdir(parents=True)
    (real / "a" / "b.ma").write_text("x")
    link = tmp_path / "link"
    try:
        os.symlink(real, link, target_is_directory=True)
    except OSError:
        pytest.skip("cannot make links here")
    assert RootMap().relative(link / "a" / "b.ma", real) == "a/b.ma"
    assert RootMap().relative(real / "a" / "b.ma", link) == "a/b.ma"
