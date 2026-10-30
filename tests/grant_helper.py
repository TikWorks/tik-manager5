from __future__ import annotations

from collections.abc import Iterable

from tik_manager5.core.records import Record
from tik_manager5.engine import Engine
from tik_manager5.engine.auth import CAPABILITIES


def grant(
    engine: Engine,
    project_id: str,
    principal_id: str,
    scope_id: str,
    capabilities: Iterable[str],
) -> Record:
    """Write a grant record of ``capabilities`` on ``scope_id`` and its subtree, as
    ``engine``'s principal. Adds to earlier grants there, where ``Grants.set_role``
    replaces them. Production writes grants through ``engine.grants``."""
    engine.ctx.authorize(engine.principal, "create_grant", scope_id)
    caps = sorted(set(capabilities))
    unknown = set(caps) - CAPABILITIES
    if unknown:
        raise ValueError(f"unknown capabilities {sorted(unknown)}")
    body = {"principal_id": principal_id, "scope_id": scope_id, "capabilities": caps}
    return engine.ctx.write(Record.new("grant", project_id, engine.principal.id, body))
