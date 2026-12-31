# Working in tik-manager5

- The roadmap: docs/decisions/0001-stage-0-defaults.md and the product documents it cites, reordered by docs/decisions/0012-publish-first.md (the publish and ingest come first). People, access and studios are 0013; local work is 0014. No TM4 feature may be dropped, except Photoshop (0020).
- `src/tik_manager5` is the engine. Python 3.9+ (Maya 2023 runs 3.9; it runs inside DCCs, TM5-156), standard library only, never imports Qt or any DCC module. No `zip(strict=)`, `match` or other 3.10+ features: use `tik_manager5.core.iters.zip_equal`.
- `bridge/tik_bridge` runs inside DCCs. It must stay Python 3.9 syntax (no `match`, no `X | Y` types
  at runtime, no `dict[str, int]` in runtime annotations without `from __future__ import annotations`).
- Records are write-once. Never add an `update` to the store port. Change goes in annotation records.
- Never order by wall clock across machines. Order versions by claimed number, events by (actor, seq).
- Every store implementation must pass `tests/store_contract.py`.
- Run `ruff check .`, `ruff format --check .` and `pytest -q` before committing.
- Use Tik Manager 4's terms exactly: project, subproject, task, category, work, work version, publish, publish version (see docs/source/developers_guide/schema.md).
- tik_manager4 is a read-only reference. Port ideas, not code wholesale, and never write to that repo.
- **Every branch looks after its documentation** (Arda, 2026-12-22). When your pull request is merged, whoever made it checks the documentation against what was merged and fixes it in a small follow-up pull request of its own. How, and what to check: "After a pull request is merged" in docs/maintaining/documentation.md.
