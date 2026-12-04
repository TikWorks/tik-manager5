"""This machine's name, one rule everywhere (standard library only).

``socket.gethostname()`` is ``studio-ws1.local`` on a Mac and often a full domain name on
Linux, while other places strip the domain: a version saved as ``ws1.local`` was then not
"saved on this machine" for a ``tik local send --all`` that called it ``ws1``. Every record,
store actor and machine check uses :func:`host_name`.
"""

from __future__ import annotations

import socket

__all__ = ["host_name", "same_host", "short_host"]


def short_host(name: str) -> str:
    """A machine name without its domain (``ws1.local`` -> ``ws1``)."""
    return str(name or "").split(".")[0]


def host_name() -> str:
    """This machine's name, without its domain."""
    return short_host(socket.gethostname()) or "localhost"


def same_host(a: str, b: str) -> bool:
    """Whether two recorded machine names are one machine; records written before every
    writer stripped the domain still match (case aside, as DNS)."""
    return short_host(a).casefold() == short_host(b).casefold()
