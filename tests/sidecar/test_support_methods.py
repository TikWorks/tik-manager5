"""support.* methods (TM5-162): diagnostics, the bundle and the opt-in update check."""

from __future__ import annotations

import json
import urllib.request
import zipfile

import pytest

from tik_manager5 import __version__


def test_diagnostics_names_the_project_and_principal(opened):
    c = opened["call"]
    diag = c("support.diagnostics")
    assert diag["engine_version"] == __version__ and diag["principal"]
    assert diag["project"]["label"] == "Demo" and diag["project"]["id"]
    assert "log_tail" in diag and "log_level" in diag


def test_bundle_writes_a_zip(opened, tmp_path):
    out = opened["call"]("support.bundle", path=str(tmp_path / "d.zip"), extra={"hub_version": "x"})
    with zipfile.ZipFile(out["path"]) as bundle:
        facts = json.loads(bundle.read("diagnostics.json"))
        assert facts["hub_version"] == "x" and "verify.txt" in bundle.namelist()
        assert "settings.json" in bundle.namelist()


def test_update_check_is_off_until_turned_on(rpc, tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the network was used")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    off = rpc.call("support.check_updates", {})
    assert off["status"] == "off" and off["current"] == __version__.lstrip("v")
    with pytest.raises(ValueError, match="off"):
        rpc.call("support.download_update", {"release": {"installer": "https://x.test/i"}})
    feed = tmp_path / "feed.json"
    feed.write_text(json.dumps({"approved": "99.0.0", "releases": []}))
    for key, value in (("check", True), ("feed", str(feed)), ("channel", "beta")):
        rpc.call(
            "settings.set", {"scope": "user", "section": "updates", "key": key, "value": value}
        )
    on = rpc.call("support.check_updates", {})
    assert on["status"] == "newer" and on["approved"] and on["release"]["version"] == "99.0.0"
    assert on["channel"] == "beta"
