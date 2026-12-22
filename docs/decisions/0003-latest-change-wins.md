# 0003: The latest change to an annotation wins

Status: accepted on 2026-10-09.

## Context

Annotations (label, status, tag, deleted, subproject_type) used to resolve to
the value written by the target's creator, then the greatest record id. So if
Arda created a subproject and deleted it, Adam could never restore it: Arda's
delete kept winning. A later rename by anyone but the creator could be ignored
for good. The owner chose "latest change wins".

"Latest" cannot mean the newest `created_at`: CLAUDE.md forbids ordering by wall
clock across machines.

## Decision

Latest is decided by what each writer had seen, a causal order:

- Every new annotation carries `body.supersedes`: the ids of every actor's latest
  annotation of that (target, field) in the writer's index, refreshed just before
  writing. The engine fills it; callers never pass it.
- Within one actor, a later event `seq` supersedes earlier annotations, as before.
- The value is the one head (annotation nothing supersedes). Several heads mean
  concurrent edits on machines that had not seen each other: the greatest record
  id wins as a deterministic tie-break (UUIDv7 roughly follows time, but it is not
  trusted as "latest"), and the index reports the conflict
  (`IndexPort.conflicts`) so the hub can show it.
- Annotations without `supersedes` (older ones, TM4 imports) supersede only their
  own actor's earlier ones. Notes stay a log and supersede nothing.

## Consequences

- Restoring, renaming or retyping after someone else's change now sticks.
- A writer whose store is behind (FileStore sync lag) produces a concurrent head,
  not a lost write; the next edit by anyone who sees both settles it.
- `LocalCache` stores `supersedes` per annotation; its schema version went to 4,
  so existing caches rebuild.
- Details: `docs/source/developers_guide/schema.md`, Annotations.
