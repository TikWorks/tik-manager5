"""The sidecar entrypoint: ``run(argv)``; also ``python -m tik_manager5.sidecar``.

Startup: bind 127.0.0.1 on an ephemeral port, write the discovery file, print
one ready line to stdout, serve. Shutdown (idle timeout, stdin closed with
``--parent-stdin``, ``engine.shutdown``, SIGTERM/SIGINT): stop serving, remove
the discovery file, return 0.

The ready line is JSON without the token (stdout often ends up in logs)::

    {"event": "ready", "pid": 1234, "port": 51234, "discovery": "/run/user/1000/tik/sidecar.json"}
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

from tik_manager5 import __version__
from tik_manager5.engine import Principal
from tik_manager5.sidecar.api import PROTOCOL_VERSION, Dispatcher, SidecarApi, default_principal
from tik_manager5.sidecar.discovery import remove_discovery, write_discovery
from tik_manager5.sidecar.server import DEFAULT_MAX_BODY, SidecarServer

__all__ = ["build_parser", "run"]

LOG = logging.getLogger("tik_manager5.sidecar")

#: Seconds a shutting-down sidecar waits for caches still closing (and the snapshots they
#: are writing to the share) before the process exits.
SHUTDOWN_WAIT = 30.0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tik sidecar", description="Serve the TM5 engine to the hub over localhost JSON-RPC."
    )
    parser.add_argument("--port", type=int, default=0, help="TCP port on 127.0.0.1 (0: any free)")
    parser.add_argument(
        "--runtime-dir",
        type=Path,
        default=None,
        help="Where to write sidecar.json (default: the per-user runtime directory)",
    )
    parser.add_argument(
        "--idle-timeout",
        type=float,
        default=0,
        help="Exit after this many seconds without a request (0: never)",
    )
    parser.add_argument(
        "--parent-stdin",
        action="store_true",
        help="Exit when stdin reaches end of file (the launching hub died)",
    )
    parser.add_argument(
        "--principal",
        default=None,
        help="Who to act as: a request, honoured only in open access mode or with --service "
        "(--test-mode trusts it as given)",
    )
    parser.add_argument("--principal-name", default="", help="Display name of the principal")
    parser.add_argument(
        "--service",
        action="store_true",
        help="Run as a service (the farm): a service person may act for people",
    )
    parser.add_argument(
        "--test-mode",
        action="store_true",
        help="Tests only: trust --principal and RPC principal and policy as given",
    )
    parser.add_argument(
        "--max-body", type=int, default=DEFAULT_MAX_BODY, help="Largest request body in bytes"
    )
    parser.add_argument("--log-level", default="WARNING", help="Python logging level")
    return parser


def _watch_stdin(server: SidecarServer) -> None:
    stream = sys.stdin.buffer if sys.stdin is not None else None
    try:
        while stream is not None and stream.read(4096):
            pass
    except (OSError, ValueError):
        pass
    LOG.info("stdin closed; shutting down")
    server.request_stop()


def run(argv: list[str] | None = None) -> int:
    """Run the sidecar until it is told to stop. Returns the exit code."""
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, str(args.log_level).upper(), logging.WARNING),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    from tik_manager5.support import logs

    logs.start("sidecar")
    principal = (
        Principal(args.principal, args.principal_name or args.principal, "user")
        if args.principal
        else default_principal()
    )
    if args.test_mode and args.principal:
        api = SidecarApi(principal, service=args.service)
    else:
        api = SidecarApi(None, service=args.service, requested=args.principal)
    server = SidecarServer(
        Dispatcher(api),
        port=args.port,
        max_body=args.max_body,
        idle_timeout=args.idle_timeout,
    )
    api.on_shutdown = lambda: server.request_stop(delay=0.2)
    info = {
        "pid": os.getpid(),
        "port": server.port,
        "token": server.token,
        "started_at": datetime.now(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z"),
        "version": __version__,
        "protocol_version": PROTOCOL_VERSION,
    }
    try:
        path = write_discovery(args.runtime_dir, info)
    except BaseException:
        server.close()
        raise

    previous: dict[int, object] = {}
    if threading.current_thread() is threading.main_thread():
        for signum in (signal.SIGINT, signal.SIGTERM):
            previous[signum] = signal.signal(signum, lambda *_: server.request_stop())

    try:
        server.start()
        if args.parent_stdin:
            threading.Thread(
                target=_watch_stdin, args=(server,), name="tik-sidecar-stdin", daemon=True
            ).start()
        ready = {"event": "ready", "pid": info["pid"], "port": server.port, "discovery": str(path)}
        print(json.dumps(ready), flush=True)
        LOG.info("serving on %s", server.url)
        while not server.stop_event.wait(0.5):
            pass
    finally:
        server.close()
        api.close_all(wait=SHUTDOWN_WAIT)  # let a snapshot being written finish
        remove_discovery(path, server.token)
        for signum, handler in previous.items():
            signal.signal(signum, handler)
    return 0
