"""What the hub does with plugins, as a mixin of the main window.

- Validate while you work (TM5-108): a work version's quick checks show as a "3 issues"
  badge and an issues list in the details; Fix and Select run in the attached DCC
  (``dcc.fix``, ``dcc.select``), as the publish window's do.
- The plugin kit (TM5-110): Projects > Plugins... lists every validator, extractor, ingestor
  and hook with its scope, version, DCCs and load errors, and writes new ones.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt

if TYPE_CHECKING:
    from tik_manager5_hub.main_window import MainWindow


class PluginActions:
    def run_quick_check(self: MainWindow, version: dict[str, Any], plugin: str, action: str):
        """Fix or Select what a quick check found, in the attached DCC's open scene."""
        if not self.api.dcc or action not in ("fix", "select"):
            return
        self.set_status(f"{action.title()}ing {plugin}...")
        self.setCursor(Qt.CursorShape.BusyCursor)
        api = self.api

        def done(result: dict[str, Any]) -> None:
            self.unsetCursor()
            self.refresh_dcc_state_later()
            self.set_status(result.get("message") or "Done")

        def failed(exc: BaseException) -> None:
            self.unsetCursor()
            self.fail(exc, f"Could not {action} {plugin}")

        self.background.run(lambda: api.call(f"dcc.{action}", plugin=plugin), done, failed)

    def show_plugins(self: MainWindow) -> None:
        """The Plugins view: every plugin the studio has, where it comes from, what broke."""
        from tik_manager5_hub.views.plugins_dialog import PluginsDialog

        dialog = PluginsDialog(self.api, self.background, parent=self)
        dialog.load()
        dialog.exec()
