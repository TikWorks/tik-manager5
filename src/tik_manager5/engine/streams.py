"""Numbered streams: claiming the next number, moving pointers forward, finding abandoned claims.

Work versions and publish versions share these rules. A number is claimed with an
exclusive create before anything is written, so two artists never get the same
number, and a number whose save failed is never reused.
"""

from __future__ import annotations

import logging
import os
import random
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from tik_manager5.core.errors import ClaimCollision, PointerConflict, StoreBusy, TikError
from tik_manager5.core.machine import host_name
from tik_manager5.store.port import Claim, ClaimState, StorePort

__all__ = [
    "CLAIM_BUDGET",
    "MAX_CLAIM_ATTEMPTS",
    "MAX_POINTER_ATTEMPTS",
    "claim_next",
    "advance_pointer",
    "abandoned_claims",
]

LOG = logging.getLogger(__name__)

MAX_CLAIM_ATTEMPTS = 64
# A busy stream (many artists saving one work at once) keeps a save trying
# this long before it refuses. Attempts alone ran out in seconds on a NAS.
CLAIM_BUDGET = 120.0
MAX_POINTER_ATTEMPTS = 16


def claim_next(
    store: StorePort,
    stream_id: str,
    owner_token: str,
    user: str,
    *,
    extra: dict | None = None,
    host: str | None = None,
) -> Claim:
    """Claim the next free number in ``stream_id``.

    Loops on ``ClaimCollision`` until at least ``MAX_CLAIM_ATTEMPTS`` tries and
    ``CLAIM_BUDGET`` seconds are both spent, then raises ``StoreBusy``.
    """
    info = {
        "user": user,
        "host": host or host_name(),
        "pid": os.getpid(),
        **(extra or {}),
    }
    start = time.monotonic()
    number = store.highest_claimed(stream_id) + 1
    attempt = 0
    while True:
        try:
            return store.claim(stream_id, number, owner_token, info)
        except ClaimCollision:
            attempt += 1
        if attempt >= MAX_CLAIM_ATTEMPTS and time.monotonic() - start >= CLAIM_BUDGET:
            raise StoreBusy(
                f"could not claim a number in {stream_id} after {attempt} attempts"
                f" over {CLAIM_BUDGET:.0f} s"
            )
        if attempt >= 8:
            # Past the first few rivals, back off with jitter so the crowd spreads out.
            time.sleep(random.uniform(0.0, min(2.0, 0.05 * 2 ** min(attempt - 8, 6))))
        # Someone else got it; jump past whatever is claimed now.
        number = max(number + 1, store.highest_claimed(stream_id) + 1)


def advance_pointer(
    store: StorePort, name: str, record_id: str, number: int, number_of: Callable[[str], int | None]
) -> bool:
    """Point ``name`` at ``record_id`` unless it already points at an equal or higher number.

    Pointers are hints, so this never raises: a lost race re-reads and retries,
    and any store error is logged and swallowed. Returns True if we moved it.
    """
    for _ in range(MAX_POINTER_ATTEMPTS):
        try:
            current = store.read_pointer(name)
            if current is not None:
                if current.value == record_id:
                    return False
                current_number = number_of(current.value)
                if current_number is not None and current_number >= number:
                    return False
            store.swap_pointer(name, record_id, current.revision if current else None)
            return True
        except PointerConflict:
            continue
        except TikError as exc:
            LOG.warning("could not move pointer %s: %s", name, exc)
            return False
    LOG.warning("gave up moving pointer %s after %d attempts", name, MAX_POINTER_ATTEMPTS)
    return False


def _parse_time(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def abandoned_claims(
    store: StorePort,
    stream_id: str,
    recorded_numbers: set[int],
    *,
    stale_after: timedelta = timedelta(hours=1),
    now: datetime | None = None,
    claims: list[Claim] | None = None,
) -> list[Claim]:
    """Claims that will never become a record, marked ``ClaimState.ABANDONED``.

    ``claims``: the stream's claims when the caller already listed them, so they
    are not read again.

    A claim is abandoned when its owner said so (``abandon_claim``), or when it
    is still ``claiming`` with no record of its number and either a higher
    number is already recorded (its writer moved on) or it is older than
    ``stale_after``. The age test reads another machine's clock, so it is only a
    hint for the hub, never used for ordering.
    """
    now = now or datetime.now(timezone.utc)
    highest_recorded = max(recorded_numbers, default=0)
    out = []
    for claim in store.list_claims(stream_id) if claims is None else claims:
        if claim.state == ClaimState.RECORDED or claim.number in recorded_numbers:
            continue
        if claim.state == ClaimState.ABANDONED:
            out.append(claim)  # the owner released it, or the store aged it out
            continue
        claimed_at = _parse_time(claim.claimed_at)
        stale = claimed_at is not None and now - claimed_at >= stale_after
        if stale or claim.number < highest_recorded:
            out.append(replace(claim, state=ClaimState.ABANDONED))
    return out
