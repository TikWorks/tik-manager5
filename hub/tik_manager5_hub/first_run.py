"""Show the first-run card and apply its choices (TM5-161), mixed into ``MainWindow``."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

from tik_manager5_hub.api import HubError
from tik_manager5_hub.dccs import KNOWN_DCCS, DccResolver, display_name
from tik_manager5_hub.layout import ui_state
from tik_manager5_hub.views.first_run import FirstRunCard

if TYPE_CHECKING:
    from tik_manager5_hub.main_window import MainWindow

STUDIO_STORE = ".tik-studio"


def describe_studio(folder: str) -> str:
    """One line on what choosing ``folder`` as the studio folder does."""
    if os.path.isdir(os.path.join(folder, STUDIO_STORE)):
        return f"{os.path.basename(os.path.normpath(folder))} is a studio folder: you join it."
    if os.path.isdir(folder):
        return "Not a studio folder yet: one starts here when its settings are first saved."
    return "This folder does not exist yet."


class FirstRunActions:
    def needs_first_run(self: MainWindow) -> bool:
        """Only in a hub of its own, before anything was set up or the card dismissed."""
        ui = ui_state(self.settings)
        return not (
            ui.get("first_run")
            or self.api.dcc
            or self.api.is_open
            or self.settings.recent_projects
            or self.settings.projects_root
        )

    def found_dccs(self: MainWindow) -> list[tuple[str, str]]:
        resolver = DccResolver(self.settings.dcc_executables)
        out = []
        for dcc in KNOWN_DCCS:
            try:
                exe = resolver.resolve(dcc)
            except OSError:
                exe = None
            if exe is not None:
                out.append((display_name(dcc), exe.path))
        return out

    def maybe_show_first_run(self: MainWindow) -> FirstRunCard | None:
        if getattr(self, "first_run_card", None) is not None:
            return self.first_run_card
        if not self.needs_first_run():
            return None
        studio = ""
        try:
            found = self.api.raw("settings.get")
            studio = str(((found.get("where") or {}).get("studio") or {}).get("folder") or "")
        except Exception:  # noqa: BLE001 - no studio known: the field starts empty
            studio = ""
        card = FirstRunCard(
            self.settings.projects_root,
            studio,
            self.found_dccs(),
            describe_studio,
        )
        card.done.connect(self.finish_first_run)
        card.skipped.connect(lambda: self.finish_first_run(None))
        self.first_run_card = card
        self.start_page.show_side_card(card)
        return card

    def finish_first_run(self: MainWindow, choices: dict[str, Any] | None) -> None:
        ui = ui_state(self.settings)
        if choices is None:
            ui["first_run"] = "skipped"
        else:
            ui["first_run"] = "done"
            if choices.get("projects_root"):
                self.settings.projects_root = os.path.normpath(choices["projects_root"])
            ui["access_mode"] = choices.get("access_mode") or "shared"
            folder = choices.get("studio_folder") or ""
            if folder:
                try:
                    self.api.raw(
                        "settings.set",
                        scope="user",
                        section="general",
                        key="studio_folder",
                        value=os.path.normpath(folder),
                    )
                except HubError as exc:
                    self.fail(exc, "Could not set the studio folder")
        self.settings.save()
        card = getattr(self, "first_run_card", None)
        if card is not None:
            card.hide()
            card.deleteLater()
            self.first_run_card = None
        if choices is not None:
            self.set_status("Set up. Change any of it later in Settings.")
