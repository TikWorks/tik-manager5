"""The Tik Manager 5 gateway: serves a project to external seats, with every request
authorized and audit-logged, and receives their submissions into the studio's inbox.

Proprietary (gateway/LICENSE). Run it with ``python gateway/run_gateway.py serve``. What a
seat's machine and the studio's inbox need stays in the LGPL engine (``tik_manager5.seats``,
``tik_manager5.engine.seats``, ``tik_manager5.inbox``). See
docs/decisions/0007-gateway-and-external-seats.md.
"""
