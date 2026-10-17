"""Copy Diagnostics and the diagnostics zip (TM5-162)."""

from __future__ import annotations

import json
import logging
import zipfile

from tik_manager5 import __version__
from tik_manager5.support import diagnostics, logs


def test_collect_and_text_name_versions_paths_and_the_log_tail(tmp_path):
    path = logs.setup("hub", directory=tmp_path)
    logging.getLogger("tik_manager5").warning("something odd")
    diag = diagnostics.collect(hub_version="0.1.0", project={"id": "p1", "root": "/p"})
    assert diag["engine_version"] == __version__ and diag["log_file"] == str(path)
    assert diag["log_session"] == logs.SESSION_ID and diag["os"]
    assert any("something odd" in line for line in diag["log_tail"])
    text = diagnostics.as_text(diag)
    assert f"Engine: {__version__}" in text and "Tik Manager hub: 0.1.0" in text
    assert "Project: id p1, root /p" in text and "something odd" in text


def test_redact_hides_secrets_in_fields_and_setting_items():
    settings = {
        "items": [
            {"section": "trackers", "key": "api_token", "value": "s3cret"},
            {"section": "general", "key": "studio_folder", "value": "/studio"},
        ],
        "password": "hunter2",
        "nested": {"ShotGrid_API_Key": "k", "empty_token": ""},
    }
    clean = diagnostics.redact(settings)
    assert clean["items"][0]["value"] == "<redacted>"
    assert clean["items"][1]["value"] == "/studio"
    assert clean["password"] == "<redacted>" and clean["nested"]["ShotGrid_API_Key"] == "<redacted>"
    assert clean["nested"]["empty_token"] == ""


def test_bundle_holds_facts_logs_settings_and_verify(tmp_path):
    folder = tmp_path / "logs"
    logs.setup("hub", directory=folder)
    logging.getLogger("tik_manager5").info("hello")
    (folder / "maya.jsonl").write_text('{"message": "from maya"}\n')
    (folder / "notes.txt").write_text("not a log")
    diag = diagnostics.collect()
    out = diagnostics.write_bundle(
        tmp_path / "out" / "diag.zip",
        diag,
        settings={"token": "x"},
        verify="OK",
        log_folder=folder,
    )
    with zipfile.ZipFile(out["path"]) as bundle:
        names = set(bundle.namelist())
        assert {"diagnostics.json", "diagnostics.txt", "settings.json", "verify.txt"} <= names
        assert {"logs/hub.jsonl", "logs/maya.jsonl"} <= names and "logs/notes.txt" not in names
        assert json.loads(bundle.read("settings.json")) == {"token": "<redacted>"}


def test_verify_summary_reports_or_says_why_not(tmp_path):
    assert diagnostics.verify_summary(None) == "No project was open."
    assert "could not finish" in diagnostics.verify_summary(tmp_path)
