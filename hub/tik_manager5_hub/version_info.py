"""The version Info view and Continue from This Version (TM5-160), mixed into MainWindow."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import QDialog

from tik_manager5_hub.api import HubError
from tik_manager5_hub.views.details_panel import delivery_text, origin_text
from tik_manager5_hub.views.dialogs import FormDialog
from tik_manager5_hub.views.info_dialog import InfoDialog

if TYPE_CHECKING:
    from tik_manager5_hub.main_window import MainWindow


class VersionInfoActions:
    def show_info(self: MainWindow, record: dict[str, Any], title: str = "") -> InfoDialog | None:
        """Every field of a version (or any record), its history and links."""
        try:
            info = self.api.call("records.info", record_id=record["id"])
        except HubError as exc:
            self.fail(exc, "Could not read it")
            return None
        work = self.works_panel.selected_work() or {}
        if not title:
            number = str(record.get("number_text") or "")
            title = f"{work.get('label', '')} {number}".strip() if number else ""
        body = (record.get("record") or {}).get("body") or {}
        came_from = delivery_text(body) or origin_text(
            body, int(body.get("number") or 0), getattr(self.details, "version_numbers", {}) or {}
        )
        dialog = InfoDialog(
            info, title, parent=self, dcc=str(work.get("dcc") or ""), came_from=came_from
        )
        self.info_dialog = dialog
        dialog.exec()
        return dialog

    def continue_from(self: MainWindow, version: dict[str, Any]) -> dict[str, Any] | None:
        """TM4's "save as new version" from an old one: a verified copy of its file as the
        next work version, derived from it. The old one is left as it was."""
        work = self.works_panel.selected_work() or {}
        number = str(version.get("number_text") or "")
        dialog = FormDialog(
            self,
            "Continue from This Version",
            f"Copies {work.get('label', '')} {number} as its next version, so you carry on "
            f"from {number}. {number} itself stays as it is.",
            action="Save New Version",
        )
        dialog.add_notes("notes", "Notes", f"Continued from {number}")
        rule = self.notes_rule("work_version")
        if rule:
            dialog.require_notes("notes", rule)
        self._add_plan_card(dialog)
        body = (version.get("record") or {}).get("body") or {}
        self._plan_next(dialog, work.get("id"), str(body.get("file_format") or "") or "")
        dialog.apply = lambda d: self.api.call(
            "work_versions.continue_from",
            work_version_id=version["id"],
            notes=d.value("notes").strip(),
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        made = dialog.result_value or {}
        body = made.get("body") or {}
        self.reveal_work(work.get("id") or made.get("parent_id"), made.get("id"))
        self.set_status(f"Saved v{int(body.get('number') or 0):03d} from {number}")
        return made
