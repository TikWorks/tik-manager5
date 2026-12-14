# 0017: A publish saves unsaved changes over the work version it publishes

Status: accepted on 2026-12-13. Arda decided it after a Trigger publish made a work version
nobody asked for. Amends decision 0012, point 5.

*Points 2 and 3 amended on 2026-12-14 by decision 0018: a published work version is saved over too,
unless its publish holds no copy of the scene.*

## Context

Decision 0012, point 5, said a scene with unsaved changes is versioned up before it is
published, so the publish always points at a work version that cannot change (TM5-106).
In practice a publish with unsaved changes left the artist on a new work version they never
chose: a Trigger rigger on `face_Rig_v006` who edited the publish list and pressed Tik Publish
got a `v007` made for them, and a publish from it.

Arda's reason, in his words: "when I publish something, I am basically saying 'This is the
version I like and approve' and it only makes sense to match that with the current work
version. Creating a new work version on top is waste of footprint."

Tik Manager 4 worked this way. Its publisher saved the open scene in place before
extracting (`tik_manager4/objects/publisher.py`, `Publisher.extract`, and
`ui/dialog/publish_dialog.py`, `extract_all`: `save_scene()` first) and published from the
work version that was open.

## Decision

1. In every DCC, a publish whose scene has unsaved changes, whose file was saved over outside
   Tik Manager, or which a validator's fix changed, **saves the scene over the open work
   version first**, through Tik Manager's Save, and publishes from that work version. The
   artist stays on it.
2. The engine re-records the work version's scene hash on that save (the `scene_sha256`
   annotation, as every Save does), so the publish still points at a work version whose file
   is exactly what was published. What TM5-106 protects is kept: a work version that was
   published never changes.
3. Only when the engine refuses the save, a new work version is made first, with the publish
   notes, and the publish comes from it: the open work version is published already (frozen),
   it is someone else's, or its file is on another machine. These are the cases a plain Save
   becomes Increment Version too.

## Consequences

- `Session._seal` in the bridge saves through `engine.save` and falls back to the increment
  only on `IncrementVersionRequired`. A publish's `details` says "saved the scene over v006
  to publish from" or, in the fallback, "saved the scene as v007 to publish from".
- Trigger's own Save of a session that is a Tik Manager work goes through Tik Manager's Save,
  so a save from Trigger never leaves the work version's record stale.
- Decision 0012 point 5 carries a pointer to this record.
