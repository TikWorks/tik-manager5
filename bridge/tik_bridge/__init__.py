"""Tik Manager 5 DCC bridge: the DCC menus, the hub's attachment and the scene handlers.

This package runs inside DCC Pythons (Maya 2022 ships 3.9), so it keeps
Python 3.9 syntax and imports nothing that needs compiling. Qt and DCC modules
are imported lazily: every module here imports in a plain Python.

Layout:

- ``qt``: PySide6 / PySide2 shim.
- ``handlers``: ``DccHandler`` base and the Maya and standalone handlers.
- ``session``: the scene actions (Save, New Version, Save New Work, Publish Scene), no Qt.
- ``dcc_host``: the sidecar inside the DCC, which serves the actions to the hub.
- ``scene_presence``: who has this open, kept current while a hub follows the DCC.
- ``maya_setup``: Maya module file, userSetup and menu/shelf installer.
"""

__version__ = "5.0.0a2"
