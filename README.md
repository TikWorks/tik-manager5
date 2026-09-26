# Tik Manager 5

A pipeline and project manager for VFX, animation and game studios. It keeps
every save as its own version, turns publishes into packages other people can
rely on, and never silently overwrites anyone's work. It needs no server.

This repository is in early development (Phase 1, Foundation).

## Layout

| Path | What it is | License |
|---|---|---|
| `src/tik/` | The engine: records, the file store, save and publish rules. Python 3.11+, no dependencies, never imports Qt. | LGPL-3.0-or-later |
| `bridge/tik_bridge/` | The small panel inside each DCC. Python 3.9 syntax. | LGPL-3.0-or-later |
| `tests/` | Unit, contract and concurrency tests. | |
| `docs/decisions/` | Architecture decisions. | |

## Develop

```
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

TM4 lives at https://github.com/masqu3rad3/tik_manager4 and keeps being maintained.
