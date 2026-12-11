"""External seats: a freelancer working on a studio's project through its gateway.

The gateway itself is a separate program in the repository's ``gateway/`` folder (``python
gateway/run_gateway.py serve``). What a seat's machine needs stays in the LGPL engine: the
wire format (``tik_manager5.seats.protocol``), the client (``tik_manager5.seats.client``),
this machine's seats (``tik_manager5.seats.local``) and the local sandbox
(``tik_manager5.seats.sandbox``). What a seat may see is ``tik_manager5.engine.seats``; the
studio's inbox is ``tik_manager5.inbox``. Standard library only.
See docs/decisions/0007-gateway-and-external-seats.md.
"""

from tik_manager5.seats.client import GatewayClient
from tik_manager5.seats.errors import (
    SeatError,
    SeatForbidden,
    SeatNotJoined,
    SeatRefused,
    SeatUnauthorized,
    SeatUnreachable,
)
from tik_manager5.seats.local import SeatProfile, SeatProfiles
from tik_manager5.seats.protocol import decode_invitation, encode_invitation
from tik_manager5.seats.sandbox import PullResult, Sandbox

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
