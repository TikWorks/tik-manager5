"""The relay: hands out version numbers from one place so sync-folder teams never get two v006.

The service itself is a separate program in the repository's ``relay/`` folder
(``python relay/run_relay.py serve``). ``tik_manager5.relay.client`` talks to
it, ``tik_manager5.relay.local`` keeps this machine's secret per project. The engine uses them
through ``tik_manager5.engine.numbering``. Standard library only. See docs/decisions/0004-relay.md.
"""

from tik_manager5.relay.client import RelayClient, check_url
from tik_manager5.relay.errors import (
    RelayError,
    RelayRefused,
    RelayRejected,
    RelaySecretMissing,
    RelayUnreachable,
)
from tik_manager5.relay.local import LocalRelaySettings, ProjectRelaySettings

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
