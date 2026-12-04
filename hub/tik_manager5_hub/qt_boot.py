"""Import Qt for the hub, without PySide6's per-module source scan.

PySide6 hooks ``import``: every module imported after it is read back as source text
(``inspect.getsource``) to see whether it mentions PySide6, for its optional ``__feature__``
switches (snake_case, true_property). The hub never uses them, and on Windows that scan of
some 300 modules cost about 0.3 s of every start. Import this module before any other hub
module that imports Qt; it turns the scan off for the modules imported afterwards (they
keep Qt's normal names).
"""

from __future__ import annotations

import sys

import PySide6.QtCore  # noqa: F401 - loads shiboken and its import hook

__all__ = ["quiet_feature_scan"]


def quiet_feature_scan() -> bool:
    """Skip the source scan; True when PySide6's hook was found and quieted."""
    feature = sys.modules.get("shibokensupport.feature")
    if feature is None or not hasattr(feature, "_mod_uses_pyside"):
        return False
    feature._mod_uses_pyside = lambda _module: False
    return True


quiet_feature_scan()
