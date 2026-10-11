"""Reversible, filesystem-safe encoding for ids that become file or folder names.

Actor ids, stream ids and pointer name segments end up on disk. They must
survive every filesystem a studio uses (NTFS, SMB, APFS, ext4, FAT on a USB
stick, sync folders) and they must round-trip, because ``read_events`` reports
the real actor id.

The encoding is percent-style: bytes outside ``[a-z0-9_-]`` (and ``.`` in the
middle of a name) become ``%XX`` of their UTF-8 bytes. Upper case letters are
escaped too, so ``Arda`` and ``arda`` stay distinct on case-insensitive
filesystems. Windows reserved device names (``CON``, ``NUL``, ``COM1``...) get
their first character escaped, as do leading and trailing dots.
"""

from __future__ import annotations

__all__ = ["encode_component", "decode_component", "MAX_COMPONENT"]

#: Leave room for suffixes like ``.json`` and temp-file decorations under the
#: 255-byte limit most filesystems share.
MAX_COMPONENT = 160

_SAFE = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_-.")

_RESERVED = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(10)}
    | {f"lpt{i}" for i in range(10)}
    | {"com¹", "com²", "com³", "lpt¹", "lpt²", "lpt³"}
)


def _escape(ch: str) -> str:
    return "".join(f"%{b:02X}" for b in ch.encode("utf-8"))


def encode_component(value: str) -> str:
    """Encode ``value`` as one safe path component. Raises ``ValueError`` if unusable."""
    if not isinstance(value, str) or not value:
        raise ValueError("a path component must be a non-empty string")
    out = [c if c in _SAFE else _escape(c) for c in value]
    # Leading dots hide files on POSIX and "." / ".." are special; trailing dots
    # are silently stripped by Windows.
    if value[0] == ".":
        out[0] = _escape(".")
    if value[-1] == ".":
        out[-1] = _escape(".")
    # Windows treats "nul", "nul.txt", "NUL.json" as the NUL device.
    stem = value.split(".", 1)[0].lower()
    if stem in _RESERVED and out[0] == value[0]:
        out[0] = _escape(value[0])
    encoded = "".join(out)
    if len(encoded) > MAX_COMPONENT:
        raise ValueError(f"{value!r} is too long to use as a file name")
    return encoded


def decode_component(encoded: str) -> str:
    """Inverse of ``encode_component``."""
    raw = bytearray()
    i = 0
    while i < len(encoded):
        ch = encoded[i]
        if ch == "%":
            raw.append(int(encoded[i + 1 : i + 3], 16))
            i += 3
        else:
            raw.extend(ch.encode("utf-8"))
            i += 1
    return raw.decode("utf-8")
