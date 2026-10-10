"""The Tik Manager 5 gateway: serves a project to external seats, with every request
authorized and audit-logged, and receives their submissions into the studio's inbox.

Proprietary (gateway/LICENSE). Run it with ``python gateway/run_gateway.py serve``. What a
seat's machine and the studio's inbox need stays in the LGPL engine (``tik.seats``,
``tik.engine.seats``, ``tik.inbox``). See docs/decisions/0007-gateway-and-external-seats.md.
"""
