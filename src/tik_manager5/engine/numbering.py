"""How the engine claims a number: with claim files alone, or from the project's relay first.

Without a relay, ``streams.claim_next`` claims the next number with an exclusive
create of its claim file. That is atomic on a real file share, not on a sync folder
(Dropbox, Google Drive), where two machines can both create ``v00006.claim``.

A project that names a relay (a ``relay`` annotation on its project record, set by
``tik relay use``) gets every number from the relay instead. The engine then still
writes the claim file, with the relay's number, so the folder layout and every
reader stay as they were. The relay only ever sees ids and numbers.

When the relay cannot be reached the claim fails with a sentence saying so. It
never falls back to claim files on its own: that would bring the duplicates back.
Offline mode (``tik relay offline <project> on``) is that fallback, chosen on
purpose. See docs/decisions/0004-relay.md.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from tik_manager5.core.errors import ClaimCollision, StoreBusy, TikError
from tik_manager5.core.machine import host_name
from tik_manager5.engine import streams
from tik_manager5.relay.client import RelayClient
from tik_manager5.relay.errors import (
    RelayError,
    RelayRejected,
    RelaySecretMissing,
    RelayUnreachable,
)
from tik_manager5.relay.local import LocalRelaySettings
from tik_manager5.store.port import Claim, StorePort

__all__ = ["RELAY_FIELD", "Numbering", "RelayStatus"]

LOG = logging.getLogger(__name__)

#: The project annotation that names the relay (a URL; null turns the relay off).
RELAY_FIELD = "relay"

#: How long the hub's status check waits for the relay, in seconds.
STATUS_TIMEOUT = 2.0

ClientFactory = Callable[..., RelayClient]


@dataclass(frozen=True)
class RelayStatus:
    """What the hub shows about a project's relay.

    ``state`` is ``off`` (no relay), ``connected``, ``unreachable``, ``rejected``
    (wrong secret), ``no_secret`` (this machine has none) or ``offline`` (offline
    mode is on here).
    """

    state: str
    url: str | None = None
    message: str = ""

    @property
    def configured(self) -> bool:
        return self.url is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "configured": self.configured,
            "url": self.url,
            "state": self.state,
            "message": self.message,
        }


class Numbering:
    """Claims numbers for one engine, through the project's relay when it has one."""

    def __init__(
        self,
        settings: LocalRelaySettings | None = None,
        client_factory: ClientFactory = RelayClient,
    ):
        self.settings = settings or LocalRelaySettings()
        self._client_factory = client_factory

    # Configuration -------------------------------------------------------------------
    @staticmethod
    def project_of(index: Any, record_id: str) -> str | None:
        """The project record above ``record_id`` (or itself). When the chain does not reach
        it (an ancestor not synced here yet), the store's one project record, as
        ``EngineContext.project_id`` finds it: a relay project must never drop to claim
        files on its own. None only for a store with no project record."""
        lineage = index.lineage(record_id)
        if lineage:
            top = index.find(lineage[-1])
            if top is not None and top.kind == "project":
                return top.id
        projects = index.records("project")
        return projects[0].id if projects else None

    @staticmethod
    def relay_url(index: Any, project_id: str | None) -> str | None:
        if project_id is None:
            return None
        value = index.value(project_id, RELAY_FIELD)
        return value if isinstance(value, str) and value else None

    def _client(self, url: str, project_id: str, **options: Any) -> RelayClient:
        secret = self.settings.for_project(project_id).secret
        if not secret:
            raise RelaySecretMissing(
                f"this project claims version numbers through the relay at {url}, and this "
                "machine has no secret for it. Ask whoever runs the relay for the project's "
                "secret, then run `tik relay use <project folder> --secret <secret>`."
            )
        return self._client_factory(url, project_id, secret, **options)

    # Claims --------------------------------------------------------------------------
    def claim_next(
        self,
        store: StorePort,
        index: Any,
        stream_id: str,
        owner_token: str,
        user: str,
        *,
        extra: Mapping[str, Any] | None = None,
        host: str | None = None,
    ) -> Claim:
        """Claim the next number of ``stream_id``: from the relay when the project has one."""
        index.refresh()  # a relay set (or turned off) on another machine applies at once
        project_id = self.project_of(index, stream_id)
        url = self.relay_url(index, project_id)
        if url is None or project_id is None:
            return streams.claim_next(store, stream_id, owner_token, user, extra=extra, host=host)
        if self.settings.for_project(project_id).offline:
            LOG.warning(
                "relay offline mode is on: claiming in %s with claim files alone", stream_id
            )
            return streams.claim_next(
                store,
                stream_id,
                owner_token,
                user,
                extra={**(extra or {}), "relay": "offline"},
                host=host,
            )
        client = self._client(url, project_id)
        info = {
            "user": user,
            "host": host or host_name(),
            "pid": os.getpid(),
            **(extra or {}),
            "relay": "issued",
        }
        # The hint carries the claims this machine already sees (made before the relay,
        # or in offline mode) so the relay starts above them.
        hint = store.highest_claimed(stream_id)
        for _ in range(streams.MAX_CLAIM_ATTEMPTS):
            try:
                number = client.claim(stream_id, owner_token, hint)
            except RelayUnreachable as exc:
                raise RelayUnreachable(
                    f"could not get a version number: {exc}. This project takes its numbers "
                    "from that relay, so nothing was saved. Start the relay, or, if it will "
                    "stay down, turn on offline mode with `tik relay offline <project folder> "
                    "on` (two machines may then take the same number)."
                ) from None
            try:
                return store.claim(stream_id, number, owner_token, info)
            except ClaimCollision:
                # A claim file already holds that number here (claimed offline, or before
                # the relay). The relay's number is spent; ask for one above both.
                self._release(client, stream_id, number, owner_token)
                hint = max(number, store.highest_claimed(stream_id))
        raise StoreBusy(
            f"could not claim a number in {stream_id} after {streams.MAX_CLAIM_ATTEMPTS} attempts"
        )

    def abandon(
        self,
        store: StorePort,
        index: Any,
        stream_id: str,
        number: int,
        owner_token: str,
        reason: str = "",
    ) -> Claim:
        """The owner gives up a claim. The relay is told too, as a courtesy: its status
        then counts the number abandoned. A relay that is down changes nothing here."""
        claim = store.abandon_claim(stream_id, number, owner_token, reason)
        if claim.extra.get("relay") == "issued":
            project_id = self.project_of(index, stream_id)
            url = self.relay_url(index, project_id)
            if url is not None and project_id is not None:
                try:
                    client = self._client(url, project_id)
                except RelayError as exc:
                    LOG.warning("could not tell the relay v%03d was abandoned: %s", number, exc)
                else:
                    self._release(client, stream_id, number, owner_token)
        return claim

    @staticmethod
    def _release(client: RelayClient, stream_id: str, number: int, owner_token: str) -> None:
        try:
            client.abandon(stream_id, number, owner_token)
        except TikError as exc:
            LOG.warning("could not tell the relay v%03d was abandoned: %s", number, exc)

    # Status --------------------------------------------------------------------------
    def status(self, index: Any, project_id: str | None) -> RelayStatus:
        """Whether ``project_id`` uses a relay and whether it answers. Never raises."""
        return self.probe(self.relay_url(index, project_id), project_id)

    def probe(self, url: str | None, project_id: str | None) -> RelayStatus:
        """Ask the relay at ``url`` (a signed ``status`` call). Needs no index, so a caller
        can run it outside its locks. Never raises."""
        if url is None or project_id is None:
            return RelayStatus("off")
        if self.settings.for_project(project_id).offline:
            return RelayStatus(
                "offline",
                url,
                "Offline mode is on: numbers are claimed without the relay on this machine.",
            )
        try:
            client = self._client(url, project_id, timeout=STATUS_TIMEOUT, retries=0)
            client.status()
        except RelaySecretMissing as exc:
            return RelayStatus("no_secret", url, str(exc))
        except RelayRejected as exc:
            return RelayStatus("rejected", url, str(exc))
        except RelayUnreachable as exc:
            return RelayStatus(
                "unreachable",
                url,
                f"{exc}. Saving a new version will fail until it is back (or offline mode is on).",
            )
        except (RelayError, ValueError) as exc:
            return RelayStatus("unreachable", url, str(exc))
        return RelayStatus("connected", url, f"Version numbers come from the relay at {url}.")
