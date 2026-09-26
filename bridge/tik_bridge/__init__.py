"""Tik Manager 5 DCC bridge: the in-DCC panel, the Qt shim and the DCC scene handlers.

This package runs inside DCC Pythons (Maya 2022 ships 3.9), so it keeps
Python 3.9 syntax and imports nothing that needs compiling. Qt and DCC modules
are imported lazily: every module here imports in a plain Python.

Layout:

- ``qt``: PySide6 / PySide2 shim.
- ``handlers``: ``DccHandler`` base and the Maya and standalone handlers.
- ``session``: the panel's brain (Save, Increment Version, Save New Work, Publish Scene,
  hub), no Qt.
- ``panel``: the small Qt panel over ``session``.
- ``maya_setup``: Maya module file, userSetup and menu/shelf installer.
"""

__version__ = "5.0.0.dev0"
