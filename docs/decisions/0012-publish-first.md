# 0012: The publish comes first: category definitions, validators, extracts and ingests

Status: accepted on 2026-10-14.
Amended by 0019.

## Context

Arda's review on 2026-10-14: TM5 had no publish window, no validators, no extracts and no
ingest mechanism, "which IS the MOST powerful aspect of the Tik Manager". In a real Maya
the bridge only loads entry-point plugins, none ship, so every publish falls back to a
copy of the scene file. The hub's publish dialog is a notes box, and the DCC's per-step
`details` are dropped before they reach the artist.

What makes TM4 different, read from `objects/publisher.py`, `dcc/*_core.py`,
`ui/dialog/publish_dialog.py` and `defaults/category_definitions.json`:

- The category is the publish contract: an ordered list of validators and extracts that
  applies in every DCC, edited in settings with no code.
- Extracts and ingests dispatch on the category (`category_functions`); ingests follow
  the source publish's category.
- Inherited metadata feeds validators, extract settings, previews and save checks.
- A small plugin API (ignorable, autofixable, selectable; the file stem is the id) with
  drop-in studio plugins.
- LIVE and PROMOTED stable paths, with USD sublayer stubs.
- Snapshot publishes of plain files and folders.

Its weak spots: only the dialog enforced validation, ignoring left no record, ingests
matched by extension only, there was no scene inventory, and a publish saved the work
file in place.

## Decision

1. Phase 1 work is reordered: the publish (Jira epic TM5-99) and ingest with scene
   awareness (TM5-100) come before more DCCs, and before any Phase 2 screen. Phase 2
   engines already built (relay, gateway, inbox, tracker sync) stay in the code, on hold.
2. The category definition is what a publish runs. The workflow runner from 0006 is the
   engine underneath; there is no separate workflows screen for artists.
3. The engine enforces the gates on every path (hub, headless, farm, inbox). A publish
   version records every validator's result and, when ignored, the reason.
4. Ingests match by element type first, then by file extension, and receive the source
   publish's category.
5. Publishing a scene with unsaved changes versions it up first, so the publish always
   points at a write-once work version.
   *Amended on 2026-12-13 by decision 0017: the unsaved changes are saved over the open
   work version, which is published; a new one is made only when that one may not change.*
6. TM4 commons plugins load through the adapter; TM5 also ships native plugins, starting
   with TM4's full Maya set.

The roadmap (Draft 2) was kept outside the repository.

## Consequences

- New plugin scopes: studio (commons), project (`.tik/plugins`), user.
- New sidecar and DCC methods for validate, fix and select with structured results.
- `publish_version` bodies gain a `validations` list.
- The hub gains a publish window, a category editor, an ingest panel and a scene
  inventory.
