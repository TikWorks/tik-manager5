"""Errors a seat's client raises. All are ``TikError``s with a sentence a person can act on."""

from __future__ import annotations

from tik_manager5.core.errors import TikError

__all__ = [
    "SeatError",
    "SeatUnreachable",
    "SeatUnauthorized",
    "SeatForbidden",
    "SeatRefused",
    "SeatNotJoined",
]


class SeatError(TikError):
    """Something went wrong talking to the studio's gateway as an external seat."""

    def __init__(self, message: str, code: str = ""):
        super().__init__(message)
        self.code = code


class SeatUnreachable(SeatError):
    """No gateway answered (down, wrong address, no network)."""


class SeatUnauthorized(SeatError):
    """The gateway does not accept this seat's credentials: expired, unknown or revoked
    (``code`` says which: ``revoked``, ``expired``, ``unauthorized``)."""


class SeatForbidden(SeatError):
    """The seat may not do this: the record is outside its assignments (HTTP 403)."""


class SeatRefused(SeatError):
    """The gateway refused one request (``code`` says why)."""


class SeatNotJoined(SeatError):
    """This machine has not joined that seat (``tik seat join``)."""
