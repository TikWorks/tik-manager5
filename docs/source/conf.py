"""The documentation site: Sphinx reads the Markdown pages in this folder and writes the
Python API pages from the source code on every build (docs/maintaining/documentation.md)."""

from __future__ import annotations

import re
import sys
from pathlib import Path

DOCS = Path(__file__).resolve().parent
ROOT = DOCS.parents[1]
sys.path[:0] = [str(ROOT / "src"), str(DOCS / "_ext")]

project = "Tik Manager 5"
author = "TikWorks"
copyright = "TikWorks"  # noqa: A001 - Sphinx's name for it
release = re.search(
    r'__version__ = "([^"]+)"',
    (ROOT / "src" / "tik_manager5" / "__init__.py").read_text(encoding="utf-8"),
).group(1)
version = release

extensions = [
    "myst_parser",
    "sphinx.ext.autodoc",  # not used itself: autoapi needs its docstring event
    "autoapi.extension",
    "sphinx_design",
    "sphinx_copybutton",
    "sphinxext.opengraph",
    "tik_docs",  # _ext/tik_docs.py: the tables made from the code
]

# Pages ------------------------------------------------------------------------------------
source_suffix = {".md": "markdown", ".rst": "restructuredtext"}
exclude_patterns = ["_build"]
myst_enable_extensions = ["attrs_block", "attrs_inline", "colon_fence", "deflist", "substitution"]
myst_heading_anchors = 4
myst_substitutions = {"version": release}

# The Python API, read from the source without importing it ----------------------------------
autoapi_type = "python"
autoapi_dirs = [
    str(ROOT / "src" / "tik_manager5"),
    str(ROOT / "bridge" / "tik_bridge"),
    str(ROOT / "relay" / "tik_relay"),
    str(ROOT / "gateway" / "tik_gateway"),
]
# Loose files that a DCC runs: the shipped plugins and start-up scripts are not an API.
autoapi_ignore = [
    "*/tik_bridge/plugins/*/*/*",
    "*/tik_bridge/*_setup/*/*",
    "*/tik_bridge/tm4_helpers/*/*",
]
autoapi_root = "api"
autoapi_add_toctree_entry = False
autoapi_member_order = "bysource"
autoapi_options = ["members", "undoc-members", "show-inheritance", "show-module-summary"]
autoapi_python_class_content = "both"
autoapi_keep_files = False
autosummary_generate = False

# "type" and "Sequence" name several things in the API; the first one is not always right.
suppress_warnings = ["ref.python"]

# Look ---------------------------------------------------------------------------------------
html_theme = "furo"
html_title = "Tik Manager 5"
html_static_path = ["_static"]
html_css_files = ["tik.css"]
html_js_files = ["zoom.js"]
html_favicon = "_static/favicon.png"
html_logo = "_static/logo.png"
html_copy_source = False
html_show_sphinx = False
pygments_style = "friendly"
pygments_dark_style = "github-dark"
html_theme_options = {
    "source_repository": "https://github.com/TikWorks/tik-manager5/",
    "source_branch": "main",
    "source_directory": "docs/source/",
    "light_css_variables": {
        "color-brand-primary": "#b85a00",
        "color-brand-content": "#b85a00",
        "color-brand-visited": "#b85a00",
    },
    "dark_css_variables": {
        "color-brand-primary": "#ff8c1a",
        "color-brand-content": "#ff9d3b",
        "color-brand-visited": "#ff9d3b",
        "color-background-primary": "#1b1b1b",
        "color-background-secondary": "#222222",
        "color-background-border": "#333333",
    },
}
ogp_site_url = "https://tik-manager5.readthedocs.io/"
ogp_image = "_static/social.png"
copybutton_prompt_text = r"\$ |> "
copybutton_prompt_is_regexp = True
