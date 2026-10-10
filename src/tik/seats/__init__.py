"""External seats: a freelancer working on a studio's project through its gateway.

The gateway itself is proprietary, in the repository's ``gateway/`` folder (``python
gateway/run_gateway.py serve``). What a seat's machine needs stays in the LGPL engine: the
wire format (``tik.seats.protocol``), the client (``tik.seats.client``), this machine's
seats (``tik.seats.local``) and the local sandbox (``tik.seats.sandbox``). What a seat may
see is ``tik.engine.seats``; the studio's inbox is ``tik.inbox``. Standard library only.
See docs/decisions/0007-gateway-and-external-seats.md.
"""

from tik.seats.client import GatewayClient
from tik.seats.errors import (
    SeatError,
    SeatForbidden,
    SeatNotJoined,
    SeatRefused,
    SeatUnauthorized,
    SeatUnreachable,
)
from tik.seats.local import SeatProfile, SeatProfiles
from tik.seats.protocol import decode_invitation, encode_invitation
from tik.seats.sandbox import PullResult, Sandbox

__all__ = [
    "GatewayClient",
    "SeatError",
    "SeatForbidden",
    "SeatNotJoined",
    "SeatRefused",
    "SeatUnauthorized",
    "SeatUnreachable",
    "SeatProfile",
    "SeatProfiles",
    "decode_invitation",
    "encode_invitation",
    "PullResult",
    "Sandbox",
]
