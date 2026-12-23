"""Tik Manager's Photoshop host: the program the Photoshop panel starts.

It runs in Tik Manager's own Python (Photoshop has none): it serves the panel's link
(``tik_bridge.photoshop_link``), and through it the hub attachment every DCC has
(``tik_bridge.hub_attach``): **Tik Manager** opens the hub attached to Photoshop (owned
by its window on Windows), **New Version**, **Publish Scene** and **Send to Review** open
only the hub's own dialog for the open document. It stops on its own
when no panel has been connected and no hub has been open for a while.

Run ``python -m tik_bridge.photoshop_setup.host`` (the installed launcher does).

Python 3.9 syntax.
"""

from __future__ import annotations

import logging
import os
import socket
import sys
import threading
import time
from typing import Any, Callable, Dict, Optional

from tik_bridge import photoshop_link
from tik_bridge.handlers.photoshop import PhotoshopHandler
from tik_bridge.hub_attach import HubAttach

__all__ = ["ATTACH", "IDLE_S", "already_running", "main", "on_message"]

LOG = logging.getLogger("tik_bridge.photoshop")

#: How long the host waits with no panel connected and no hub open before it stops.
IDLE_S = 600.0
_SCENE = threading.RLock()


def call_in_main(fn: Callable[[], Any]) -> Any:
    """One scene call at a time: the hub's requests and the panel's clicks share Photoshop."""
    with _SCENE:
        return fn()


def _send(kind: str, **fields: Any) -> None:
    link = photoshop_link.current()
    if link is not None:
        message = {"type": kind}
        message.update(fields)
        link.send(message)


def _tell(message: str) -> None:
    _send("message", level="error", text=message)


def _flash(message: str) -> None:
    _send("message", level="info", text=message)


def _ask_notes(title: str, button: str) -> Optional[str]:
    return ""  # no hub to ask: notes a script sent, if any


ATTACH = HubAttach(
    PhotoshopHandler,
    "Photoshop 2023 (24.4) or newer, with the Tik Manager 5 panel open",
    call_in_main=call_in_main,
    tell=_tell,
    flash=_flash,
    ask_notes=_ask_notes,
)

ACTIONS = ("open_hub", "increment_version", "publish", "send_to_review")


def on_message(message: Dict[str, Any]) -> None:
    """What the panel sends: a click (``action``) or a document change (``event``; with
    ``replaced`` when another document is the open one, so the ingests held for the one
    before are dropped first)."""
    kind = message.get("type")
    if kind == "event":
        if message.get("replaced"):
            ATTACH.scene_replaced()
        ATTACH.notify()
        return
    if kind != "action":
        return
    name = str(message.get("action") or "")
    if name not in ACTIONS:
        _tell("Tik Manager does not know %r." % name)
        return
    try:
        notes = message.get("notes")  # a script's; the panel's buttons open the hub's dialog
        notes = None if notes is None else str(notes)
        result = call_in_main(lambda: ATTACH.run_action(name, notes))
    except Exception as exc:  # shown in the panel, never lost
        LOG.exception("Photoshop %s failed", name)
        _send("done", action=name, ok=False, message=str(exc) or type(exc).__name__)
        return
    if result is None:  # the hub came to the front, or opened instead of the action
        _send("done", action=name, ok=name == "open_hub", message="")
        return
    details = list(getattr(result, "details", ()) or ())
    text = "\n".join([result.message] + ([] if result.ok else details))
    _send("done", action=name, ok=bool(result.ok), message=text)


def already_running(path: str) -> bool:
    """True when the link file names a host that still answers."""
    info = photoshop_link.read_link(path)
    if info is None:
        return False
    try:
        with socket.create_connection(("127.0.0.1", int(info["port"])), timeout=1):
            return True
    except (OSError, ValueError):
        return False


def log_path(link: str) -> str:
    return os.path.join(os.path.dirname(link), "host.log")


def main(argv=None, idle_s: float = IDLE_S, tick_s: float = 2.0) -> int:
    """Serve the panel until it has been gone for ``idle_s`` with no hub open."""
    path = photoshop_link.link_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    log = logging.FileHandler(log_path(path), encoding="utf-8")
    log.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(log)
    if root.level > logging.INFO or root.level == logging.NOTSET:
        root.setLevel(logging.INFO)
    try:
        return _serve(path, idle_s, tick_s)
    finally:
        root.removeHandler(log)
        log.close()


def _serve(path: str, idle_s: float, tick_s: float) -> int:
    if already_running(path):
        LOG.info("Another Tik Manager Photoshop host is running; leaving it to serve.")
        return 0
    link = photoshop_link.PhotoshopLink(on_message=on_message).start(path)
    photoshop_link.set_current(link)
    LOG.info("Serving Photoshop on 127.0.0.1:%d (Python %s)", link.port, sys.version.split()[0])
    last_seen = time.monotonic()
    try:
        while True:
            if link.connected or ATTACH.hub_running():
                last_seen = time.monotonic()
            elif time.monotonic() - last_seen > idle_s:
                LOG.info("No panel and no hub for %ds: stopping.", int(idle_s))
                return 0
            time.sleep(tick_s)
    finally:
        link.close()
        photoshop_link.set_current(None)


if __name__ == "__main__":  # pragma: no cover - the launcher's entry
    sys.exit(main())
