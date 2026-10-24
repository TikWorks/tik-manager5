# 0010: The hub is a PySide6 app, not Avalonia/.NET

Status: accepted on 2026-10-12.

## Context

The hub was first written in C# with Avalonia (`hub/src/Tik.Hub`). It talked to the engine
through the sidecar, a Python process it launched, and to a DCC through the sidecar that
DCC serves (`tik_bridge.dcc_host`).

Arda, who maintains Tik Manager, asked to move it to PySide6:

- It is slower to start and to iterate on: every change needs a .NET build.
- It is harder to test, debug and launch, and he does not know .NET, so he cannot judge what
  is easy or hard to change in it.
- It does not remove a dependency. The hub needs the engine's Python anyway, and PySide6 is
  one wheel for it (Maya 2025+ already ships it in `mayapy`).
- Building and testing across operating systems is harder: he has no macOS machine, and his
  Linux work machine has no sudo, so installing a .NET SDK there is a hurdle.

## Decision

The hub is the package `hub/tik_manager5_hub`: PySide6, Python 3.11+, run with
`python hub/run_hub.py [PROJECT_ROOT] [--focus ID] [--runtime-dir DIR]`.

- It is still one hub for every area. A DCC never gets a second main window in Qt; its
  shelf starts this hub, which attaches to the DCC's sidecar and shows the DCC bar (Save New
  Work, Increment Version, Ingest Version, Publish, Load / Import / Reference).
- On its own, the hub runs the sidecar's `Dispatcher` in its own process: the same methods
  and JSON as over HTTP, with no second process. Attached to a DCC, it calls that DCC's
  sidecar over localhost HTTP. The rest of the hub cannot tell the two apart (`api.HubApi`).
- It runs as its own process, not inside the DCC's Qt. That keeps a slow call from freezing
  the DCC, lets one hub serve any DCC, and lets a crash in one leave the other running. It
  stays on top of the DCC's main window through the native owner (Windows) or the transient
  parent (X11) of the handle the DCC reports in `engine.hello`.
- The engine stays stdlib-only and never imports Qt. Only `hub/` does.
- The bridge (`find_hub_command`) starts the hub with the first Python found in this order:
  `TIK_HUB_PYTHON`, then Tik Manager's bundled Python, then the DCC's own (`mayapy` beside
  `maya.exe`), then this process's Python, then `python3` on PATH. `TIK_HUB_COMMAND` still
  overrides it all. The DCC's own Python is skipped when it cannot run the hub (below 3.11 or
  without PySide6), as in Maya 2024 (Python 3.10, PySide2): there the bundled Python runs it.
- The engine and the bridge need Python 3.9+ (lowered from 3.11 on 2026-10-14 so Maya 2024
  runs the engine in process; Arda chose this over moving the engine out of the DCCs; lowered
  again to 3.9 for Maya 2023, TM5-156). The hub itself stays 3.11+.
- Tests run with Qt's offscreen platform under pytest and pytest-qt (`hub/pytests`). A
  stand-in Maya (`sample_project.py maya`) serves the DCC methods, so the DCC bar is tested
  without Maya.

## Consequences

- 2026-10-14: the C# hub (`hub/src`, `hub/tests`, `hub/Tik.Hub.sln`) is deleted, and nothing in
  CI or packaging uses .NET any more (Arda: "we no longer have (or should have) any
  dependencies" on it). It is in git history for porting the screens the PySide6 hub does not
  have yet: metadata, conflicts, inbox, publish workflows, trackers, New Project with TM4
  import and templates, and settings.
- The installers ship `hub/run_hub.py` and `hub/tik_manager5_hub` with PySide6-Essentials and
  shiboken6 (pinned in `packaging/python-pins.json`) in the bundled Python. Windows starts the
  hub with `pythonw.exe` (no console), macOS with a launcher script in
  `TikManager.app/Contents/MacOS`, Linux with `bin/tik-hub`. The bridge no longer falls back to
  a frozen `Tik.Hub`.
- CI's Hub jobs run `hub/pytests` with PySide6 on Linux and Windows.
- The hub keeps the C# hub's settings file and its schema, so a user's DCC paths, recent
  projects and theme carry over.
