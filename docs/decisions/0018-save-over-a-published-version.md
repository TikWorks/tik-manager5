# 0018: Save saves over a published work version whose publish holds its own copy

Status: accepted on 2026-12-14 by Arda. Amends decision 0017, points 2 and 3.

## Context

Save over a published work version became Increment Version, so a rigger who publishes,
changes and saves got a new version after every publish: `face_Rig_rig` v002, v003 and v004
were all made that way. Arda: "Whenever I make a change on a .tr file and do save, it just
automagically increments a number. This is very wrong."

The rule protected what was published. A publish version is a read-only package of its own
files, so it does not need the work file when it holds the scene itself.

Asked "When a publish has no Source copy, should Save still protect that work version?",
Arda chose "Keep protecting it": Save makes a new version only in that case, because the work
file is the only copy of what was published.

## Decision

1. Save, and a publish with unsaved changes, save over the artist's own work version,
   published or not, in every DCC and for every document and data stream.
2. One case stays frozen: a publish version made from it holds **no** copy of the scene (no
   `source` element, not a snapshot, no element that is the file byte for byte). The work
   file is then the only record of what was published, so Save becomes Increment Version and
   says why. Every default category that publishes a scene extracts Source.
3. Someone else's version and one whose file is on another machine still become Increment
   Version.

## Consequences

- `engine.is_frozen` means "a publish depends on this file". `engine.is_published` is "the
  version as last saved is published", which the status lines show; it is false again after
  a save with changes.
- A publish version's `work_version_id` names the version it came from, whose file may have
  moved on since. `work_version_sha256` and the package's own source say what it was.
- `tik verify` reports a published work version only when its file is neither what was
  published nor what Tik Manager's Save last recorded.
- An unchanged data stream reuses its publish only when that publish is of what is saved now.
