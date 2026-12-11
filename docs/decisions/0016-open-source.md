# 0016: The whole repository is open source (LGPL-3.0-or-later)

Status: accepted on 2026-12-11 (TM5-53). Arda chose LGPL-3.0-or-later for everything.

## Context

Decision 0001 made an open core: the engine, the DCC bridge and the plugin API under
LGPL-3.0-or-later, the hub, relay and gateway proprietary. Two things changed:

- **Code signing (TM5-53).** SignPath Foundation signs open-source Windows releases for free,
  but only when every component of the signed package is under an OSI-approved license with
  no commercial dual-licensing, and no part of it is proprietary. The Windows installer
  carries the hub, so a proprietary hub rules the free certificate out.
- **CI.** GitHub Actions is free with no minute limit for public repositories. The private
  repository's Actions kept stopping on billing.

Tik Manager 4 is public (GPL-3.0), so a public Tik Manager 5 follows how the project has
always worked.

## Decision

**The repository goes public and every part of it is LGPL-3.0-or-later**: engine, bridge,
hub, relay, gateway, packaging and tests. `COPYING` and `COPYING.LESSER` at the root cover
all of it; the per-folder proprietary `LICENSE` files are gone.

LGPL rather than GPL, MIT or Apache:

- It is already the engine's license: nothing that was open changes terms.
- A studio's own validators, extractors, ingests and DCC plugins may stay private. They load
  Tik Manager as a library, which the LGPL allows; under the GPL, plugins loaded in-process
  are arguably derived works, and studios avoid that.
- A fork of Tik Manager 5 itself must stay open: nobody can close it and sell it.
- It is OSI-approved, so SignPath Foundation accepts it.

## What else this changes

- The relay and gateway still ship as their own server package, never in the artist's
  installer, because artists do not run them, not because of their license.
- Release builds come only from GitHub Actions on GitHub-hosted runners (SignPath's origin
  check). The Windows installer is signed through SignPath with the SignPath Foundation
  certificate; every signing request is approved by hand. See
  [the code signing policy](../code-signing-policy.md).
- Before the repository went public its whole history was scanned (gitleaks, all branches
  and pull request heads; plus searches for local paths, e-mail addresses, host names and
  names). Nothing secret was found and no history rewrite was needed.

Cost of changing later: a relicense only adds rights for code already released under the
LGPL; it cannot take them back.
