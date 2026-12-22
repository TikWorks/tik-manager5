"""Tik Manager 4's DCC helpers, for the studio's TM4 plugins (TM5-184).

A TM4 plugin says ``from tik_manager4.dcc.maya import utils``. Inside Maya that module is
``maya/utils.py`` here: TM4's function names, arguments and results over Tik Manager 5's own
handler and plugin helpers. The same for Houdini and Blender. TM4 need not be installed;
when it is, its own modules are used.

:func:`provide` only says where the modules are: one is imported when a TM4 plugin asks for
it. The names here are listed in ``tik_manager5.plugins.tm4_adapter.TM4_HELPERS``.

Python 3.9 syntax: this runs inside DCCs.
"""

from __future__ import annotations

from pathlib import Path

__all__ = ["HELPERS_FOLDER", "provide"]

#: This folder: ``<dcc>/<module>.py``.
HELPERS_FOLDER = Path(__file__).resolve().parent


def provide(dcc: str) -> None:
    """Offer TM4's helpers for ``dcc``, the DCC this runs in, to its TM4 plugins."""
    folder = HELPERS_FOLDER / dcc.lower()
    if not folder.is_dir():
        return
    from tik_manager5.plugins.tm4_adapter import provide_compat_helpers

    provide_compat_helpers("tik_manager4.dcc." + folder.name, folder)
