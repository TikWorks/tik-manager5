"""Errors a relay client raises. All are ``TikError``s with a sentence a person can act on."""

from __future__ import annotations

from tik_manager5.core.errors import TikError

__all__ = [
    "RelayError",
    "RelayUnreachable",
    "RelayRejected",
    "RelayRefused",
    "RelaySecretMissing",
]


class RelayError(TikError):
    """Something went wrong claiming a number through the project's relay."""


class RelayUnreachable(RelayError):
    """No relay answered (down, wrong address, no network)."""


class RelayRejected(RelayError):
    """The relay answered but does not accept this project's secret."""


class RelayRefused(RelayError):
    """The relay refused one request (``code`` says why: ``not_owner``, ``not_found``...)."""

    def __init__(self, message: str, code: str = ""):
        super().__init__(message)
        self.code = code


class RelaySecretMissing(RelayError):
    """The project uses a relay but this machine has no secret for it."""
