"""A DCC whose Python comes without ``_sqlite3`` (Krita's AppImages for Linux)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

BLOCK = """
import sys
sys.modules.update(dict.fromkeys(("_sqlite3", "sqlite3", "sqlite3.dbapi2")))
"""


def run(code: str, tmp_path: Path) -> str:
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(str(REPO / part) for part in ("src", "bridge")),
        "TIK_CACHE_DIR": str(tmp_path / "cache"),
        "TIK_USER_SETTINGS": str(tmp_path / "settings.json"),
        "TIK_LOG_DIR": str(tmp_path / "logs"),
        "TIK_TEST_ROOT": str(tmp_path / "show"),
    }
    done = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


OPEN = """
import os
from tik_manager5.engine import Principal
from tik_manager5.sidecar.api import Dispatcher, SidecarApi
from tik_manager5.cache.location import default_cache_dir
root = os.environ["TIK_TEST_ROOT"]
api = SidecarApi(Principal("jane", "Jane Doe"), cache_dir=default_cache_dir())
"""


def test_the_bridge_and_the_sidecar_import_without_sqlite(tmp_path):
    code = """
import tik_bridge.hub_attach, tik_bridge.dcc_host, tik_bridge.session
import tik_manager5.sidecar.api, tik_manager5.sidecar.server, tik_manager5.localization
from tik_manager5.core import sqlite
print(sqlite.AVAILABLE)
"""
    assert run(BLOCK + code, tmp_path).strip() == "False"


def test_a_project_opens_in_memory_and_the_hubs_cache_is_left_alone(tmp_path):
    """The hub and the DCC share one cache file: a DCC that cannot read it keeps it."""
    (tmp_path / "show").mkdir()
    make = """
project = api.open(root)
api_project = project.engine.create_project("Show")
print(project.cache is not None)
api.close_all(wait=30)
"""
    assert run(OPEN + make, tmp_path).strip() == "True"
    (cache,) = (tmp_path / "cache").glob("*.sqlite")
    before = cache.read_bytes()
    read = """
project = api.open(root)
engine = project.engine
(show,) = engine.index.records("project")
sub = engine.create_subproject(show.id, "Assets", "asset")
print(project.cache, show.body["name"], [r.body["name"] for r in engine.index.children(show.id)])
api.close_all(wait=30)
"""
    assert run(BLOCK + OPEN + read, tmp_path).strip() == "None Show ['Assets']"
    assert cache.read_bytes() == before


def test_the_local_files_db_says_why_it_cannot_open(tmp_path):
    code = """
import os
from tik_manager5.localization.db import LocalDB
try:
    LocalDB(os.environ["TIK_TEST_ROOT"]).files("p")
except Exception as exc:
    print(exc)
"""
    assert "comes without SQLite" in run(BLOCK + code, tmp_path)
