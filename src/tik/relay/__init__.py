"""The relay: hands out version numbers from one place so sync-folder teams never get two v006.

The service itself is proprietary, in the repository's ``relay/`` folder
(``python relay/run_relay.py serve``). ``tik.relay.client`` talks to
it, ``tik.relay.local`` keeps this machine's secret per project. The engine uses them
through ``tik.engine.numbering``. Standard library only. See docs/decisions/0004-relay.md.
"""

from tik.relay.client import RelayClient, check_url
from tik.relay.errors import (
    RelayError,
    RelayRefused,
    RelayRejected,
    RelaySecretMissing,
    RelayUnreachable,
)
from tik.relay.local import LocalRelaySettings, ProjectRelaySettings

__all__ = [
    "RelayClient",
    "check_url",
    "RelayError",
    "RelayRefused",
    "RelayRejected",
    "RelaySecretMissing",
    "RelayUnreachable",
    "LocalRelaySettings",
    "ProjectRelaySettings",
]
