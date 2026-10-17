"""The DCC bar's Tools menu (TM5-154): the attached DCC's extensions, listed when the menu
opens (so each entry's enabled state follows the scene) and run in the DCC.

An entry that can say what it would change (``previews``: Apply Project Settings, Set FPS,
Update All Inputs) is run as a dry run first and the hub asks before applying; one with a
``confirm`` question asks it. The result shows in the status bar, its details in the
tooltip.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tik_manager5_hub.api import HubError
from tik_manager5_hub.views.dialogs import confirm

if TYPE_CHECKING:
    from tik_manager5_hub.main_window import MainWindow

__all__ = ["connect_tools", "load_tools", "run_tool"]


def connect_tools(window: MainWindow) -> None:
    """Wire the DCC bar's Tools menu to ``window`` (once, when a DCC attaches)."""
    bar = window.dcc_bar
    bar.tools_menu.aboutToShow.connect(lambda: load_tools(window))
    bar.tool_requested.connect(lambda name: run_tool(window, name))


def load_tools(window: MainWindow, refresh: bool = False) -> list[dict[str, Any]]:
    """Ask the DCC for its tools and fill the menu; returns them."""
    tools: list[dict[str, Any]] = []
    problem = ""
    if window.api.dcc and window.api.is_open:
        try:
            found = window.api.call("dcc.extensions", refresh=refresh)
            tools = list(found.get("extensions") or [])
        except HubError as exc:
            problem = f"Could not list the tools: {exc.message}"
    else:
        problem = "Open a project to use the tools."
    window.dcc_tools = tools
    window.dcc_bar.set_tools(tools, problem)
    return tools


def run_tool(window: MainWindow, name: str) -> bool:
    """Run one tool in the DCC; True when it ran and succeeded."""
    tool = next((t for t in getattr(window, "dcc_tools", []) if t["name"] == name), None)
    if tool is None:
        return False
    label = str(tool.get("label") or name)

    def run() -> dict[str, Any]:
        result = window.api.call("dcc.run_extension", name=name)
        if result.get("ok") is False:
            raise HubError(str(result.get("message") or f"{label} failed."), "DccRefused", result)
        return result

    try:
        if tool.get("previews"):
            dry = window.api.call("dcc.run_extension", name=name, dry_run=True)
            if not dry.get("ok"):
                window.set_status(str(dry.get("message") or f"{label} cannot run."), error=True)
                return False
            lines = [str(d) for d in dry.get("details") or []]
            if not lines:
                window.set_status(f"{label}: {dry.get('message') or 'nothing to change.'}")
                return True
            detail = "\n".join(f"• {line}" for line in lines)
            done: dict[str, Any] = {}
            if not confirm(
                window,
                label,
                "This changes the open scene:",
                detail,
                action="Apply",
                apply=lambda _d: done.update(run()),
            ):
                return False
            result = done
        else:
            if tool.get("confirm") and not confirm(
                window, label, str(tool["confirm"]), action="Run"
            ):
                return False
            result = run()
    except HubError as exc:
        window.set_status(f"{label}: {exc.message}", error=True)
        window.refresh_dcc_state()
        return False
    window.refresh_dcc_state()
    window.set_status(str(result.get("message") or f"{label} done."))
    window.status_text.setToolTip("\n".join(str(d) for d in result.get("details") or []))
    return True
