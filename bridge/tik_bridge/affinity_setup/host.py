"""Tik Manager's Affinity host: the program the "Tik Manager Affinity" launcher starts.

It runs in Tik Manager's own Python (Affinity has none) and serves the hub attachment
every DCC has (``tik_bridge.hub_attach``) with the file-based Affinity handler
(``tik_bridge.handlers.affinity``): the hub opens attached to it, so Load opens a work
version's working copy in Affinity, and Save New Work, New Version and Publish take the
working copy in. Given a file (``host.main([path])``), it checks that work version out
and opens it in Affinity first. It stops when the hub is closed.

Run ``python -m tik_bridge.affinity_setup.host [WORK_VERSION]`` (the launcher does).

Python 3.9 syntax.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from typing import Any, Callable, List, Optional

from tik_bridge.handlers.affinity import AffinityHandler, default_folder
from tik_bridge.hub_attach import HubAttach

__all__ = ["ATTACH", "main"]

LOG = logging.getLogger("tik_bridge.affinity")
_ONE_AT_A_TIME = threading.RLock()


def call_in_main(fn: Callable[[], Any]) -> Any:
    """One request at a time: the hub's requests share the checked-out document."""
    with _ONE_AT_A_TIME:
        return fn()


def _tell(message: str) -> None:
    LOG.warning("%s", message)
    print("Tik Manager: " + message)


def _flash(message: str) -> None:
    LOG.info("%s", message)


def _ask_notes(title: str, button: str) -> Optional[str]:
    return ""  # the hub asks for notes itself


ATTACH = HubAttach(
    AffinityHandler,
    "Tik Manager's own Python",
    call_in_main=call_in_main,
    tell=_tell,
    flash=_flash,
    ask_notes=_ask_notes,
)


def _attached() -> bool:
    started = ATTACH.started
    return ATTACH.hub_running() or bool(started is not None and started.hub_attached())


def main(argv: Optional[List[str]] = None, tick_s: float = 1.0, grace_s: float = 10.0) -> int:
    """Open the hub attached to Affinity (after checking ``argv[0]`` out, when given) and
    serve it until it has been closed for ``grace_s``."""
    folder = default_folder()
    os.makedirs(folder, exist_ok=True)
    logging.basicConfig(
        filename=os.path.join(folder, "host.log"),
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    args = list(sys.argv[1:] if argv is None else argv)
    if args:
        try:
            AffinityHandler().open(args[0], force=False)
        except RuntimeError as exc:
            _tell(str(exc))
            return 1
    result = ATTACH.show_hub()
    if result is not None and not result.ok:
        return 1
    last_seen = time.monotonic()
    try:
        while time.monotonic() - last_seen < grace_s:
            if _attached():
                last_seen = time.monotonic()
            time.sleep(tick_s)
    finally:
        if ATTACH.started is not None:
            ATTACH.started.stop()
    return 0


if __name__ == "__main__":  # pragma: no cover - the launcher's entry
    sys.exit(main())
