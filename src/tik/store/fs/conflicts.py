"""Recognise claim files, including sync tools' conflict copies.

On a sync folder two machines can both "exclusively" create ``v00006.claim``
while offline. The sync tool keeps one and renames the other. The renamed
file is a double claim, and it must be surfaced, never silently ignored:

=============  =============================================================
Dropbox        ``v00006 (Arda's conflicted copy 2026-09-25).claim``
               ``v00006 (conflicted copy 2026-09-25 (1)).claim``
Nextcloud      ``v00006 (conflicted copy 2026-09-25 101512).claim``
Google Drive   ``v00006 (1).claim``
OneDrive       ``v00006-HOSTNAME.claim``, ``v00006-HOSTNAME-2.claim``
Syncthing      ``v00006.sync-conflict-20260925-101512-ABCDEFG.claim``
=============  =============================================================

Anything else that merely starts with ``v<digits>`` (for example a localized
Dropbox label in parentheses) is matched by the generic parenthesis rule and
reported as a conflict of unknown vendor, which is the safe side.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = ["ClaimFileName", "parse_claim_filename", "claim_filename", "CLAIM_SUFFIX"]

CLAIM_SUFFIX = ".claim"


@dataclass(frozen=True)
class ClaimFileName:
    number: int
    conflicted: bool = False
    #: ``dropbox``, ``gdrive``, ``onedrive``, ``syncthing``, ``unknown`` or None.
    vendor: str | None = None


_CANONICAL = re.compile(r"^v(\d+)\.claim$")
_GDRIVE = re.compile(r"^v(\d+) \(\d+\)\.claim$")
_DROPBOX = re.compile(r"^v(\d+) \(.*conflicted copy.*\)\.claim$", re.IGNORECASE)
_PAREN = re.compile(r"^v(\d+) \(.+\)\.claim$")
_ONEDRIVE = re.compile(r"^v(\d+)-[^.\s]+\.claim$")
_SYNCTHING = re.compile(r"^v(\d+)\.sync-conflict-[^.]+\.claim$")

# Order matters: the specific vendor rules run before the generic one.
_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (_GDRIVE, "gdrive"),
    (_DROPBOX, "dropbox"),
    (_SYNCTHING, "syncthing"),
    (_ONEDRIVE, "onedrive"),
    (_PAREN, "unknown"),
)


def claim_filename(number: int) -> str:
    """The canonical file name of claim ``number``: ``v00006.claim``."""
    if number < 1:
        raise ValueError("version numbers start at 1")
    return f"v{number:05d}{CLAIM_SUFFIX}"


def parse_claim_filename(name: str) -> ClaimFileName | None:
    """Parse a file name found in a claims folder. None for anything that is not a claim."""
    if name.startswith("."):  # temp files and lock files
        return None
    m = _CANONICAL.match(name)
    if m:
        return ClaimFileName(int(m.group(1)))
    for pattern, vendor in _RULES:
        m = pattern.match(name)
        if m:
            return ClaimFileName(int(m.group(1)), conflicted=True, vendor=vendor)
    return None
