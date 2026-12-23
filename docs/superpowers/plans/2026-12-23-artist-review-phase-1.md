# Artist Review, Phase 1 (the loop) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An artist sends a work version or publish version for review, a reviewer finds it in "To review", steps through it, draws, writes frame notes and decides Approve or Retake, and the artist gets the notes back as a checklist on the version.

**Architecture:** Two new write-once record kinds (`review`, `review_note`) and two annotation fields (`review` on versions, `resolved` on notes) carry everything; one engine module (`engine/reviews.py`) owns the rules and queries, exposed through `Engine`, the sidecar (`reviews.*`) and `tik review`. The hub adds one dialog, one list and one window on top; DCC menus open the hub's dialog in a dialog-only process.

**Tech Stack:** Python 3.9 standard library (engine, bridge), PySide6 (hub), ffmpeg as an outside program, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-12-23-artist-review-design.md` (approved by Arda 2026-12-23). Section numbers below are the spec's. Phase 1 is spec section 10 item 1; compare, sound, "Go to frame", trackers, outside players and the review package are not in this plan.

## Global Constraints

- Engine `src/tik_manager5`: Python 3.9, standard library only, never imports Qt or a DCC module. No `zip(strict=)`, no `match`; use `tik_manager5.core.iters.zip_equal`.
- `bridge/tik_bridge`: Python 3.9 syntax, `from __future__ import annotations` in any file with annotations.
- Records are write-once. No `update` on the store port. Change goes in annotations.
- Never order by wall clock across actors. Notes order by frame, then author and that author's sequence (`index.event_of`). The queue orders inside a day by tree position.
- Every store still passes `tests/store_contract.py`.
- One hub. DCC menu items open the hub's dialog-only process; no DCC-side UI.
- Review code and media code are imported only when a review screen or command is used (function-level imports in `Engine`, the hub's `actions.py` and `tree_panel.py`). `hub/tools/bench_hub.py` warm open must not get slower.
- Hub look: flat panes, 2px corners, neutral greys, no pills or cards. Orange = works, cyan = publish, bright yellow (`filtered`) = "list is filtered" only. Review words and colours use none of the three.
- Words on screen, exactly: "Send to Review", "To review", "Review", "Approve", "Retake", "In review", "Approved", "Task done", "Say what to change.", "No preview: reviewers will see the thumbnail.", "ffmpeg was not found".
- Terms: project, subproject, task, category, work, work version, publish, publish version.
- No GPL code. ffmpeg is found with `tik_manager5.media.find_ffmpeg` and run as a subprocess with the no-window flag `media.py` already uses.
- Placeholder people in tests and docs: John Smith, Jane Doe.
- Before each commit: `ruff check .`, `ruff format --check .`, and the tests of the files touched. Full `pytest -q` and `pytest -q hub/pytests` at Task 13.
- Commits end with the two trailer lines the repository's sessions use (Co-Authored-By, Claude-Session).

## Review Focus

Each line is pinned by a test in the task named.

1. **The movie a review points at is gone or moved** (sync not finished, folder cleaned): the review, its notes and their pictures still open; the window says the file is missing instead of failing. Task 6 (`test_missing_media_is_reported_not_raised`), Task 11.
2. **ffmpeg is missing or fails on a file**: sending still works, the entry is a still (`frames` and `fps` null), notes carry no frame. Task 2 (`test_send_without_ffmpeg_makes_stills`).
3. **Two reviewers decide at the same moment on machines that have not met**: both annotations survive, `review_state` is the same on every machine, the conflict is listed by the existing conflict query. Task 4 (`test_two_deciders_conflict_the_existing_way`).
4. **A version with reviews is deleted, or deleted permanently**: the queue skips it; purge removes the version's `review` and `review_note` records and the `reviews` folder with it and leaves nothing dangling. Task 5 (`test_deleted_version_leaves_the_queue`, `test_purge_takes_reviews_with_it`).
5. **A long movie** (thousands of frames): frames are pulled out in windows around the playhead, and the cache folder stays under its cap. Task 6 (`test_frame_cache_stays_under_cap`).

## File Structure

| File | Responsibility |
|---|---|
| `src/tik_manager5/core/records.py`, `core/annotations.py` | The two kinds, the two fields, the `retake` status |
| `src/tik_manager5/engine/auth.py`, `engine/project.py` | Actions and owner rules |
| `src/tik_manager5/engine/reviews.py` (new) | Send, withdraw, notes, resolve, decide, queries |
| `src/tik_manager5/media.py` | `probe`, `extract_frames` |
| `src/tik_manager5/core/settings.py` | `review.self_approve`, `review.approve_promotes` |
| `src/tik_manager5/sidecar/reviews.py` (new) | `reviews.*` methods |
| `src/tik_manager5/commands/review.py` (new) | `tik review` |
| `hub/tik_manager5_hub/review_frames.py` (new) | Per-machine frame cache for one movie |
| `hub/tik_manager5_hub/views/draw_canvas.py` (new) | Picture with strokes: draw, erase, undo, to and from `strokes`, burn-in |
| `hub/tik_manager5_hub/views/review_window.py` (new) | Queue, picture, notes, Approve and Retake |
| `hub/tik_manager5_hub/views/send_review.py` (new) | The Send to Review dialog and the open-notes tick list other dialogs reuse |
| `hub/tik_manager5_hub/views/tree_panel.py`, `task_status.py`, `details_panel.py`, `actions.py`, `theme.py`, `scene_dialogs.py`, `app.py` | Wiring into what exists |
| `bridge/tik_bridge/actions.py`, `hub_attach.py` | One menu item |
| `docs/source/developers_guide/schema.md` | Kinds, fields, status |

Tests: `tests/engine/test_reviews.py`, `tests/engine/test_review_queue.py`, `tests/engine/test_media.py` (extend), `tests/sidecar/test_reviews.py`, `tests/test_cli_review.py`, `hub/pytests/test_hub_review_*.py`, `tests/bridge/` (extend the menu test).

---

### Task 1: Kinds, fields, status, actions, settings

**Files:**
- Modify: `src/tik_manager5/core/records.py`, `src/tik_manager5/core/annotations.py`, `src/tik_manager5/engine/auth.py`, `src/tik_manager5/engine/project.py`, `src/tik_manager5/engine/tasks.py`, `src/tik_manager5/core/settings.py`
- Test: `tests/engine/test_reviews.py` (new), `tests/engine/test_tasks.py`

**Interfaces:**
- Produces: `KINDS` contains `"review"`, `"review_note"`. `ANNOTATION_FIELDS` contains `"review"`, `"resolved"`; `"review"` is in `RESERVED_ANNOTATION_FIELDS`. `TASK_STATUSES == ("not_started", "in_progress", "review", "retake", "done")`.
- Produces: `ACTIONS` entries `"review_own": "write_work_versions"`, `"create_review": "review"`, `"create_review_note": "review"`, `"review_note_own": "write_work_versions"`, `"annotate.review": "review"`, `"annotate.resolved": "review"`, `"resolved_own": "write_work_versions"`, `"review_note_delete_own": "write_work_versions"`.
- Produces: `Projects._owner_action` returns `"resolved_own"` for field `resolved` on a `review_note` whose version (the note's review's parent) was authored by the principal, and `"review_note_delete_own"` for field `deleted` on a `review_note` the principal created.
- Produces: project settings `review.self_approve` (bool, default False, label "Allow approving your own work") and `review.approve_promotes` (bool, default False, label "Approve promotes a publish version"), in a "Review" section registered the way `preview` is.

- [ ] **Step 1: Write the failing tests**

```python
def test_new_kinds_round_trip():
    for kind in ("review", "review_note"):
        record = Record.new(kind, "parent", "arda", {"text": "x"})
        assert Record.from_dict(record.to_dict()).kind == kind


def test_review_is_reserved_and_resolved_is_a_field():
    assert "review" in RESERVED_ANNOTATION_FIELDS
    assert is_annotation_field("resolved") and is_annotation_field("review")


def test_review_cannot_be_written_as_a_plain_annotation(engine, shot, handler):
    version = engine.new_work_version(shot["work"].id, handler)
    with pytest.raises(ValueError, match="written by its own commands"):
        engine.annotate(version.id, "review", {"state": "approved"})


def test_review_settings_default_off(engine, shot):
    assert engine.setting(shot["project"].id, "review", "self_approve") is False
    assert engine.setting(shot["project"].id, "review", "approve_promotes") is False
```

In `tests/engine/test_tasks.py`:

```python
def test_retake_is_a_status_an_assignee_may_set_and_leave(make_engine, shot):
    ...
    # assignee sets "retake", then "in_progress"; neither raises; "done" still needs the lead
```

Use the settings reader the existing settings tests use; if its name differs from `engine.setting`, follow `tests/engine/test_settings.py`.

- [ ] **Step 2: Run them; expect failures** — `pytest -q tests/engine/test_reviews.py tests/engine/test_tasks.py -k "review or retake"`: FAIL (unknown kind, unknown field, unknown status).
- [ ] **Step 3: Make the changes** listed under Interfaces. `STATUS` labels in the engine, if any, gain "Retake".
- [ ] **Step 4: Run them; expect PASS**, then `pytest -q tests/test_annotation_rule.py tests/engine/test_auth.py tests/engine/test_settings.py tests/test_docs.py`: PASS (fix any table of fields or actions those tests pin).
- [ ] **Step 5: Commit** — `git commit -m "Review: kinds, fields, Retake status, actions and settings (TM5-200)"`

---

### Task 2: Send and withdraw

**Files:**
- Create: `src/tik_manager5/engine/reviews.py`
- Modify: `src/tik_manager5/media.py`, `src/tik_manager5/engine/__init__.py`
- Test: `tests/engine/test_reviews.py`, `tests/engine/test_media.py`

**Interfaces:**
- Consumes: Task 1.
- Produces, in `media.py`: `probe(path: str | os.PathLike[str], ffmpeg: str | None = None, timeout: float = 30) -> tuple[int | None, float | None]` returning `(frames, fps)`; `(None, None)` when ffmpeg is missing, fails or the file is not a movie. It never raises.
- Produces, in `reviews.py`:
  - `STATES = ("in_review", "approved", "retake", "withdrawn")`
  - `review_state(index, version_id: str) -> str | None`
  - `media_for(engine, version: Record, preview: str | None = None) -> tuple[str, str | None, list[dict]]` returning `(media_from, preview_annotation_id, media)` by spec 5.6; each media dict is `{path, role, sha256, size, first_frame, last_frame, frames, fps}`.
  - `send(engine, version_id: str, note: str = "", *, preview: str | None = None, reviewers: Iterable[str] = (), answered: Iterable[str] = ()) -> Record` returning the `review` record.
  - `withdraw(engine, version_id: str) -> Record` returning the annotation.
- Produces, on `Engine`: `send_to_review(version_id, note="", *, preview=None, reviewers=(), answered=())`, `withdraw_review(version_id)`, both importing `reviews` inside the method.

Rules to implement (spec 5.1, 5.6, 6.1, 6.2, 6.3):
- Authorize `review_own` when the principal authored the version (`body.author` or `created_by`, `principal.is_me`), else `create_review`. Refuse where saving a work version there is refused (studio lock); do not use the tracker structure lock.
- Target must be a `work_version` or `publish_version`, not deleted; else `WrongKind`.
- If `review_state` is already `in_review`, return the open review record and write nothing.
- `reviewers`: de-duplicated principal ids; each must be someone `assignable_people(engine)` lists, else `WrongKind`. Empty means everyone who may review.
- `media`: only movies and stills a reviewer can watch (roles the preview marks as movies, then sequences, see `previews_of`); `first_frame`/`last_frame` from the preview `settings` `start_frame`/`end_frame` rounded, else `first_frame` 1 and `last_frame` `frames` (or null); `frames`, `fps` from `probe`. Publish version: elements whose role is in `body.previews`, else the newest preview of `body.work_version_id`. Nothing: the version's thumbnail as one still with `role: "thumbnail"`.
- Write the `review` record (parent = the version), then the reserved annotation `review: {"state": "in_review", "review": <id>, "note": note}` on the version.
- `answered` note ids: each gets `resolved: {"by": version_id}` (Task 3's `resolve`; until Task 3 exists the parameter is stored in `body.open_notes` only and Task 3 adds the write).
- Task status: if the task's status is `not_started`, `in_progress` or `retake`, and `tasks._may_set_status(engine, task_id, "review")` does not raise, set it to `review`. A refusal is swallowed. Never on a task a tracker owns.
- `withdraw`: `review_own` or `create_review`; only from `in_review`; writes `{"state": "withdrawn", "review": id, "note": ""}`.

- [ ] **Step 1: Write the failing tests** (helper `_preview(engine, version_id, movies=("main",), start=1001, end=1010)` built on `engine.new_preview_folder` and `engine.record_preview` as `tests/engine/test_previews.py` `_run` does; `monkeypatch` `media.probe` to return `(10, 24.0)` except where noted)

```python
def test_send_writes_one_review_and_the_state(engine, shot, handler):
    v = engine.new_work_version(shot["work"].id, handler); _preview(engine, v.id)
    review = engine.send_to_review(v.id, "blocking pass")
    assert review.kind == "review" and review.parent_id == v.id
    assert review.body["media_from"] == "preview" and review.body["note"] == "blocking pass"
    (m,) = review.body["media"]
    assert (m["first_frame"], m["last_frame"], m["frames"], m["fps"]) == (1001, 1010, 10, 24.0)
    assert review_state(engine.index, v.id) == "in_review"
    assert engine.send_to_review(v.id).id == review.id          # not sent twice

def test_one_media_entry_per_camera(...):        # two movies in one preview: len(media) == 2
def test_send_without_a_preview_sends_the_thumbnail(...):   # media_from == "thumbnail", frames is None
def test_send_without_ffmpeg_makes_stills(..., monkeypatch): # probe -> (None, None): frames, fps None; send succeeds
def test_publish_version_uses_its_preview_elements_then_its_work_version(...):  # "publish", then "work_version"
def test_send_moves_the_task_to_review_when_allowed(...):   # in_progress -> review; done stays done
def test_send_on_a_tracker_owned_task_works_and_leaves_status(...):
def test_someone_elses_version_needs_review(make_engine, shot, handler):  # ADAM with write_work_versions only: PermissionDenied
def test_withdraw_only_from_in_review_and_only_by_author_or_reviewer(...):
def test_send_refuses_a_work_or_a_deleted_version(...):     # WrongKind
```

`tests/engine/test_media.py`: `test_probe_returns_none_without_ffmpeg` (ffmpeg path that does not exist: `(None, None)`), and, skipped unless `find_ffmpeg(None)`, `test_probe_counts_frames_of_a_made_movie` (make 5 frames at 24 fps with `sequence_to_video`; expect `(5, 24.0)`).

- [ ] **Step 2: Run; expect FAIL** (`reviews` does not exist).
- [ ] **Step 3: Implement** to the signatures and rules above. `probe` reads `ffmpeg -i <file> -map 0:v:0 -c copy -f null -` and parses the last `frame=` and the stream's `fps`.
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** — `"Review: send a version for review and withdraw it"`

---

### Task 3: Notes, drawings, ticks

**Files:**
- Modify: `src/tik_manager5/engine/reviews.py`, `src/tik_manager5/engine/__init__.py`
- Test: `tests/engine/test_reviews.py`

**Interfaces:**
- Consumes: Task 2 (`send`, review body `media`).
- Produces:
  - `TOOLS = ("pen", "arrow", "box", "circle", "text")`
  - `add_note(engine, review_id: str, text: str = "", *, media: int | None = None, media_frame: int | None = None, media_frame_to: int | None = None, strokes: list[dict] | None = None, image: str | os.PathLike[str] | None = None, reply_to: str | None = None) -> Record`
  - `frame_label(entry: Mapping[str, Any], media_frame: int) -> int | None` (spec 5.6: `first_frame + media_frame` when `frames == last_frame - first_frame + 1`; otherwise spread evenly and rounded; None when `frames` is None)
  - `resolve(engine, note_ids: Iterable[str], by: str | None = None, *, reopen: bool = False) -> list[Record]`
  - `delete_note(engine, note_id: str) -> Record`
  - `Engine.add_review_note(...)`, `Engine.resolve_review_notes(...)`, `Engine.delete_review_note(...)` with the same parameters.

Rules (spec 5.1 to 5.4, 6.1):
- Authorize `create_review_note`, or `review_note_own` when the principal authored the review's version and `reply_to` is set. A version's author without `review` cannot write a top-level note.
- A note needs `text`, `strokes` or both; `text` is stripped, at most 4,000 characters. `media` must index the review's `media`; `media_frame` must be in `0 <= f < frames` (refused with `ValueError` when out of range or when the entry is a still); `media_frame_to >= media_frame`. `reply_to` must be a note of the same review with no `reply_to` of its own (one level).
- `strokes`: each `{id, tool, colour, width, points}`; `tool` in `TOOLS`; `points` a non-empty list of `[x, y]` with `0 <= x, y <= 1`; `text` required for tool `text`; at most 2,000 points a stroke and 200 strokes. Invalid: `ValueError` naming the stroke.
- `image`: a PNG the caller made. It is copied once into `<version preview root>/reviews/<new uuid>.png` (the folder `new_preview_folder` makes preview run folders in; add `reviews_folder(engine, version_id) -> Path` beside it in `reviews.py`), and the note stores `{path (project-relative, posix), sha256, size}`.
- `resolve`: value `{"by": by}`; `reopen=True` writes `False`. Authorize `resolved_own` or `annotate.resolved` through `engine.projects.annotate` (not reserved). Replies cannot be resolved (`WrongKind`). A note already in the asked state is skipped.
- `delete_note`: the existing `deleted` annotation; Task 1's owner rule lets the note's author do it.
- Now make Task 2's `send(answered=...)` call `resolve(engine, answered, by=version_id)` after writing the review.

- [ ] **Step 1: Write the failing tests**

```python
def test_frame_label_maps_one_to_one_and_spreads_otherwise():
    assert frame_label({"first_frame": 1001, "last_frame": 1010, "frames": 10}, 3) == 1004
    assert frame_label({"first_frame": 1001, "last_frame": 1010, "frames": 5}, 4) == 1010   # on twos
    assert frame_label({"first_frame": 1001, "last_frame": 1010, "frames": 5}, 2) == 1006   # round(1001 + 2 * 9 / 4)
    assert frame_label({"first_frame": 1, "last_frame": None, "frames": None}, 0) is None

def test_a_note_keeps_its_media_frame_and_label(...):     # media=0, media_frame=3 -> body["frame"] == 1004
def test_a_note_needs_text_or_a_drawing(...):             # ValueError
def test_a_frame_outside_the_movie_is_refused(...):       # media_frame=10 with frames=10: ValueError
def test_strokes_are_checked(...):                        # point 1.2, unknown tool, empty points, text tool without text
def test_the_picture_is_copied_once_with_its_hash(..., tmp_path):  # body["image"] sha256/size match; file under .../reviews/
def test_an_author_may_reply_but_not_open_a_note(make_engine, ...):
def test_replies_are_one_level(...):
def test_tick_and_reopen(...):                            # resolve -> value {"by": v2.id}; reopen -> False; replies refused
def test_an_artist_ticks_notes_on_their_own_work_only(make_engine, ...):
def test_send_ticks_the_notes_it_answers(...):            # send(v2, answered=[n1]) -> n1 resolved by v2
def test_a_note_is_deleted_by_its_author(...); def test_unicode_and_long_text(...)  # 4,000 kept, 4,001 refused
```

- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** — `"Review: frame notes, drawings and ticks"`

---

### Task 4: Approve and Retake

**Files:**
- Modify: `src/tik_manager5/engine/reviews.py`, `src/tik_manager5/engine/__init__.py`
- Test: `tests/engine/test_reviews.py`

**Interfaces:**
- Consumes: Tasks 2, 3; `open_notes` from Task 5 is needed by Approve, so this task adds a private `_open_note_records(engine, work_id) -> list[Record]` that Task 5 builds `open_notes` on.
- Produces: `decide(engine, version_id: str, state: str, note: str = "", *, task_done: bool = False) -> Record` (the annotation); `Engine.decide_review(version_id, state, note="", *, task_done=False)`.

Rules (spec 5.3, 6.2 to 6.4):
- `state` is `"approved"` or `"retake"`; the version must have a review (any state but never-sent); authorize `annotate.review`.
- Own version: refused with `PermissionDenied("You cannot approve your own version.")` unless project setting `review.self_approve` is on. Applies to both states.
- `retake`: refused with `ValueError("Say what to change.")` unless `note.strip()` or the current review has at least one top-level note that is not deleted.
- Writes reserved `review: {"state": state, "review": <current review id>, "note": note.strip()}`.
- `approved`: every `_open_note_records` note of the work on this version or an earlier one gets `resolved: {"by": version_id}`. "Earlier" is by version number within the same stream; for a publish version also the notes on its `work_version_id` and that work's earlier work versions.
- Task status, each only if `_may_set_status` allows and the task is not tracker-owned: `retake` sets `retake`; `approved` with `task_done=True` sets `done`; `approved` otherwise leaves it.
- `approved` on a publish version with `review.approve_promotes` on: call `engine.promote_publish_version(version_id, "Approved in review")`; a `PermissionDenied` there is swallowed and the annotation still stands. The return carries no flag; Task 7's sidecar reports `promoted` by reading the pointer after.

- [ ] **Step 1: Write the failing tests**

```python
def test_approve_needs_nothing_and_closes_open_notes(make_engine, shot, handler): ...
    # ADAM (review) notes on v1, retake; ARDA sends v2; ADAM approves v2 -> v1's note resolved by v2
def test_retake_without_a_reason_is_refused(...):          # ValueError, match "Say what to change."
def test_retake_with_only_a_line_is_enough(...); def test_retake_moves_the_task_to_retake(...)
def test_nobody_approves_their_own_version_unless_the_project_allows(...):
def test_approve_leaves_the_task_unless_task_done(...):    # review stays review; task_done=True -> done
def test_a_decision_can_be_changed(...):                   # retake then approved: state approved, two annotations
def test_send_again_after_retake_starts_a_new_review(...): # different review id, state in_review
def test_approve_promotes_only_when_set_and_allowed(make_engine, ...):
def test_two_deciders_conflict_the_existing_way(make_engine, backend, shot, handler): ...
    # two engines that have not refreshed decide differently; after refresh both report the same
    # review_state, and engine.index.conflicts(v.id, "review") is non-empty on both
def test_decide_on_a_never_sent_version_is_refused(...)
```

- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** — `"Review: Approve and Retake"`

---

### Task 5: Queries, purge, schema page

**Files:**
- Modify: `src/tik_manager5/engine/reviews.py`, `src/tik_manager5/engine/__init__.py`, `src/tik_manager5/engine/purge.py` (and `deletion.py` if it lists kinds), `docs/source/developers_guide/schema.md`
- Test: `tests/engine/test_review_queue.py` (new), `tests/engine/test_delete_and_purge.py`, `tests/test_docs.py` stays green

**Interfaces:**
- Produces (all plain dicts, JSON-safe):
  - `note_dict`: `{id, review_id, version_id, by, at, text, media, media_frame, media_frame_to, frame, strokes, image, reply_to, resolved, resolved_by, replies}`; `image` is the absolute path or None; `resolved_by` is a version id or None; `replies` is a list of `note_dict` (empty on a reply).
  - `review_dict`: `{id, version_id, by, at, note, media_from, media, reviewers, state, decision, notes}`; `media` entries gain `abs_path` and `exists`; `state` is this review's own latest state (a later review on the same version does not change an older one's); `decision` is `{state, by, at, note}` or None; `notes` are top-level notes ordered by `(media, media_frame or -1, author, author sequence)`.
  - `reviews_of(engine, version_id: str) -> list[dict]`, newest first by the `supersedes` chain of the version's `review` annotations (never by time).
  - `open_notes(engine, work_id: str) -> list[dict]`: `note_dict` plus `version_number`, `version_kind`; not resolved, not deleted, not replies; ordered by version number then as above.
  - `summary(engine, version_id: str) -> dict | None`: `{state, review_id, open_notes, notes}` for row words; None when never sent.
  - `may_review(engine, version_id: str) -> bool`.
  - `queue(engine) -> list[dict]`: rows `{version_id, review_id, kind, day, path, work, number, sender, note, thumbnail, for_me, mine}` for versions whose state is `in_review`, not deleted, that `may_review`, and not authored by the principal unless `review.self_approve` is on (`mine` true then). `day` is the first 10 characters of the review record's creation time. Ordered: `day` descending, then `for_me` first, then tree position (the label path from the project down, then version number).
  - `Engine.reviews_of`, `Engine.open_review_notes(work_id)`, `Engine.review_queue()`, `Engine.review_summary(version_id)`.
- `queue` starts from `engine.index.annotation_targets("review")`; it must not list every version.
- Purge: permanently deleting a version, work, or anything above removes its `review` and `review_note` records and the version's `reviews` folder, by the same route purge uses for a version's previews.

- [ ] **Step 1: Write the failing tests**

```python
def test_queue_lists_what_i_may_review_and_did_not_send(make_engine, shot, handler): ...
def test_queue_puts_named_reviewers_first_then_tree_order(...)
def test_queue_groups_by_the_senders_day(...):              # two reviews, records made with different created days
def test_self_approve_puts_my_own_versions_in_my_queue(...)
def test_deleted_version_leaves_the_queue(...)
def test_queue_does_not_walk_versions(engine, shot, handler, monkeypatch): ...
    # 30 versions, 1 sent; monkeypatch index.work_versions to raise; queue() still returns 1 row
def test_reviews_of_orders_by_supersedes_not_clock(...):    # second review record given an older timestamp
def test_notes_order_by_frame_then_author_sequence(...)
def test_open_notes_follow_the_work_across_versions_and_its_publish(...)
def test_summary_counts(...):                               # {"state": "retake", "open_notes": 2, "notes": 3, ...}
def test_missing_media_is_reported_not_raised(...):         # delete the movie file: media[0]["exists"] is False
```

`tests/engine/test_delete_and_purge.py`: `test_purge_takes_reviews_with_it` (after purging the version: no `review`/`review_note` record has it as ancestor, the `reviews` folder is gone, `queue()` is empty, `index.rebuild()` raises nothing).

- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.**
- [ ] **Step 4: Document.** In `schema.md`: add both kinds to "Kinds and bodies" with the bodies of spec 5.1; add `review` and `resolved` under "Annotations"; add a "### Reviews" subsection with spec 5.3, 5.5, 5.6 in short; add `retake` wherever task statuses are listed, with the line that an older TM5 shows it as Not started.
- [ ] **Step 5: Run** `pytest -q tests/engine/test_review_queue.py tests/engine/test_reviews.py tests/engine/test_delete_and_purge.py tests/test_docs.py tests/test_file_store.py tests/test_memory_store.py`: PASS.
- [ ] **Step 6: Commit** — `"Review: queue, notes of a work, purge, schema page"`

---

### Task 6: Frames from a movie

**Files:**
- Modify: `src/tik_manager5/media.py`
- Create: `hub/tik_manager5_hub/review_frames.py`
- Test: `tests/engine/test_media.py`, `hub/pytests/test_hub_review_frames.py` (new)

**Interfaces:**
- Produces, in `media.py`: `extract_frames(movie, folder, start: int, count: int, *, height: int = 1080, ffmpeg: str | None = None, timeout: float = 120) -> list[str]`: writes JPEGs `000000.jpg`-style named by 0-based frame index for frames `start .. start+count-1` (scaled down to `height` when taller, never up), returns their paths; raises `MediaError` on failure. Frame exactness: select by frame number (`select='between(n,start,end)'`, `-vsync 0`, `-start_number start`), not by seeking to a time.
- Produces, in `review_frames.py` (no Qt widgets; `QImage` loading is the caller's):
  - `CACHE_CAP = 2 * 1024**3`, `WINDOW = 48`
  - `class FrameStore`: `__init__(self, movie: str, sha256: str, frames: int, *, root: Path | None = None, ffmpeg: str | None = None)`; `path(self, index: int) -> Path | None` (the cached JPEG or None); `ensure(self, index: int) -> list[Path]` (pulls the `WINDOW` frames around `index` that are missing, blocking; the window calls it on a worker thread); `available(self) -> bool` (ffmpeg found and the movie exists); `trim(root: Path, cap: int = CACHE_CAP) -> int` static, removes least recently used movie folders until under `cap`, returns bytes freed.
  - Cache root: the per-machine cache folder the hub already uses for thumbnails (find it in `hub/tik_manager5_hub`; add a `review_frames` folder there), one subfolder per movie `sha256`.

- [ ] **Step 1: Write the failing tests.** Engine (skipped without ffmpeg): `test_extract_frames_are_the_frames_asked_for` (make a 12-frame movie whose frame N is a solid grey of value `N * 20`; extract `start=5, count=3`; files `000005.jpg..000007.jpg`; mean pixel of `000006.jpg` within 6 of 120). `test_extract_frames_raises_media_error_on_a_bad_file`. Hub: `test_store_reports_unavailable_without_ffmpeg`, `test_store_ensure_fills_a_window_and_reuses_it` (fake `extract_frames` with `monkeypatch`, count calls), `test_frame_cache_stays_under_cap` (three fake movie folders of 1 MB, `trim(root, cap=2 MB)` removes the least recently used one).
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** — `"Review: exact frames from a movie and their cache"`

---

### Task 7: Sidecar and command line

**Files:**
- Create: `src/tik_manager5/sidecar/reviews.py`, `src/tik_manager5/commands/review.py`
- Modify: `src/tik_manager5/sidecar/api.py` (register the module as `sidecar/tasks.py` is; add `review` to version dicts), `src/tik_manager5/cli.py`, the sidecar method list in the docs if `tests/test_docs.py` pins it
- Test: `tests/sidecar/test_reviews.py`, `tests/test_cli_review.py`

**Interfaces:**
- Consumes: Tasks 2 to 5.
- Produces sidecar methods, declared with `@method` like `tasks.*`, all taking the project handle:
  - `reviews.send {version_id, note?, preview?, reviewers?, answered?}` -> `{review: review_dict}`
  - `reviews.withdraw {version_id}` -> `{state}`
  - `reviews.queue {}` -> `{rows: queue row[], count}`
  - `reviews.get {version_id}` -> `{reviews: review_dict[], open_notes: note_dict[], may_review, may_decide, author_is_me}` (`open_notes` is the work's)
  - `reviews.open_notes {work_id}` -> `{notes: note_dict[]}`
  - `reviews.note {review_id, text?, media?, media_frame?, media_frame_to?, strokes?, image_path?, reply_to?}` -> `{note: note_dict}`
  - `reviews.resolve {note_ids, by?, reopen?}` -> `{written}`
  - `reviews.delete_note {note_id}` -> `{}`
  - `reviews.decide {version_id, state, note?, task_done?}` -> `{state, promoted}`
  - `reviews.send_options {version_id}` -> `{previews: [{id, label, movies}], people: assignable_people(), open_notes, unsaved: null, state}` for the Send dialog
- Produces: every work version and publish version dict the sidecar returns gains `review: summary(...) | None`. Find the one place those dicts are built (near `_preview_dict` in `sidecar/api.py`) and add it there; it must cost one index lookup per version when no review exists.
- Produces CLI: `tik review list [--project ROOT] [--json]`, `tik review show VERSION [--json]`, `tik review send VERSION [-m NOTE]`, `tik review approve VERSION [-m NOTE] [--task-done]`, `tik review retake VERSION -m NOTE`. `VERSION` is an id or a path the way other `tik` commands take one (`commands/_common.py`). Errors print the engine's message and exit non-zero, as `commands/access.py` does.

- [ ] **Step 1: Write the failing tests.** Sidecar (follow `tests/sidecar/test_tasks.py` for the harness): `test_send_then_queue_then_note_then_decide_round_trip`, `test_version_dicts_carry_the_review_summary`, `test_get_reports_what_i_may_do`, `test_note_with_a_picture_path`, `test_errors_come_back_as_sidecar_errors_not_crashes` (retake with no reason gives the message "Say what to change."). CLI (follow `tests/test_cli_access.py`): `test_review_send_list_show_approve`, `test_review_retake_needs_a_message`, `test_review_list_json_is_the_queue`.
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** **Step 4: Run; expect PASS**, plus `pytest -q tests/sidecar tests/test_cli.py tests/test_docs.py`.
- [ ] **Step 5: Commit** — `"Review: sidecar methods and tik review"`

---

### Task 8: Retake in the hub, row words, the Review block

**Files:**
- Modify: `hub/tik_manager5_hub/views/task_status.py`, `hub/tik_manager5_hub/theme.py`, `hub/tik_manager5_hub/views/tree_panel.py`, `hub/tik_manager5_hub/views/details_panel.py`, the versions list view that paints a version row (find where `preview` badges are painted)
- Test: `hub/pytests/test_hub_tasks.py`, `hub/pytests/test_hub_review_notes.py` (new)

**Interfaces:**
- Consumes: Task 7 (`version["review"]`, `reviews.get`, `reviews.resolve`, `reviews.note`).
- Produces: `STATUSES` and `STATUS_LABELS` include `retake` / "Retake"; palette key `task_retake` (a muted red, not orange: `#c4605a` dark theme, matching-contrast value in the light theme); `MINE_ORDER = ("retake", "in_progress", "review", "not_started", "done")`.
- Produces: `review_words(summary: dict | None) -> tuple[str, str]` in `task_status.py` returning `(text, palette_key)`: None -> `("", "")`; `in_review` -> `("In review", "task_review")`; `approved` -> `("Approved", "task_done")`; `retake` with N open notes -> `("↩ N notes", "task_retake")`, N == 1 -> `"↩ 1 note"`, N == 0 -> `("↩ answered", "task_retake")`; `withdrawn` -> `("", "")`.
- Produces: `DetailsPanel` shows a "Review" block for a version whose `review` is not None: the decision line ("Jane Doe · Retake · tighten the landing"), then each top-level note as a row: tick box (enabled when `may_review` or `author_is_me`), "f1004", text, a 64 px picture when it has an image, replies indented, and a one-line reply field on Enter. Signal `review_requested(version_id: str, note_id: str)` on click of a note or of the block's "Review" button. Data is fetched with `reviews.get` when the version is shown, off the UI thread as the panel fetches previews.

- [ ] **Step 1: Write the failing tests.** `test_review_words` (the six cases above). `test_my_tasks_lists_retake_first`. `test_version_row_shows_the_review_words` (send, retake with two notes through `window.api.call`; row text contains "↩ 2 notes"). `test_review_block_lists_notes_and_ticks_write_resolved`. `test_reply_from_the_block`. `test_no_block_for_a_version_never_sent`.
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** No pills: the words are plain text in the palette colour.
- [ ] **Step 4: Run; expect PASS**, plus `pytest -q hub/pytests/test_hub_tasks.py` and the details panel tests.
- [ ] **Step 5: Commit** — `"Hub: Retake status, review words on versions, notes on the version"`

---

### Task 9: Send to Review in the hub

**Files:**
- Create: `hub/tik_manager5_hub/views/send_review.py`
- Modify: `hub/tik_manager5_hub/actions.py`, `hub/tik_manager5_hub/views/details_panel.py` (▾ menu), the version right-click menu
- Test: `hub/pytests/test_hub_send_review.py` (new)

**Interfaces:**
- Consumes: `reviews.send_options`, `reviews.send`.
- Produces: `class OpenNotes(QWidget)` in `send_review.py`: `set_notes(notes: list[dict])`, `ticked() -> list[str]`, hidden when empty; one tick box per note ("v012 · f1004 · arm pops"), none pre-ticked, heading "Open notes on this work".
- Produces: `class SendReviewDialog(QDialog)`: `__init__(self, parent, options: dict, version: dict)`; fields: preview menu (hidden with one or no preview), one-line text, "For" (a people menu with tick marks, empty = everyone), `OpenNotes`, buttons Send and Cancel; `values() -> dict` with `note, preview, reviewers, answered`. With no preview it shows "No preview: reviewers will see the thumbnail."
- Produces: `MainWindow.send_to_review(version: dict) -> bool` in `actions.py` (imports `send_review` inside); menu entries "Send to Review" on a version's right-click menu and in the details panel's ▾ menu, both kinds of version; hidden when the version's state is `in_review` (then "Withdraw from Review" shows instead, for the author or a reviewer).
- Produces: a "Send to Review" tick box (off by default, remembered per user) in Create Preview (`create_preview`, sends the open scene's work version with the preview just made and the Label as the line) and in Publish Scene (sends the publish version made, publish note as the line); `OpenNotes` appears in New Version and Publish Scene, and its ticks are written with `reviews.resolve {note_ids, by: <new version id>}` after the version exists.

- [ ] **Step 1: Write the failing tests** (drive dialogs with the `dialogs` fixture): `test_send_from_the_version_menu_writes_a_review`, `test_dialog_offers_previews_only_when_there_are_several`, `test_no_preview_line`, `test_for_list_is_the_assignable_people`, `test_open_notes_are_listed_unticked_and_ticks_resolve`, `test_withdraw_replaces_send_while_in_review`, `test_create_preview_tick_sends_with_the_label`, `test_publish_scene_tick_sends_the_publish_version`, `test_new_version_ticks_notes_it_answers`.
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** **Step 4: Run; expect PASS**, plus the existing preview, publish and increment dialog tests.
- [ ] **Step 5: Commit** — `"Hub: Send to Review, and ticks for the notes a version answers"`

---

### Task 10: To review

**Files:**
- Modify: `hub/tik_manager5_hub/views/tree_panel.py`, `hub/tik_manager5_hub/actions.py` (or wherever `set_mine` is driven and the tree's data is refreshed)
- Test: `hub/pytests/test_hub_review_queue.py` (new)

**Interfaces:**
- Consumes: `reviews.queue`.
- Produces: `TreePanel.review_button` ("To review", or "To review  3" with the count in plain grey, never the `filtered` yellow), shown only when the last `reviews.queue` call was allowed and the person may review (`rows` returned, or `count == 0` with permission; hide on a permission error); `TreePanel.set_mode(mode: str)` with `"all"`, `"mine"`, `"review"`, `set_mine(bool)` kept as a wrapper; in `review` mode the tree lists day headings (group nodes as My tasks uses: "Today", "Yesterday", then the date) with a "Review all" action on the heading, and under each a row per version: thumbnail, `path`, "v012", sender, the line. Signals: selecting a row emits the existing selection signal so the works list and details panel show that version; `review_requested(version_ids: list[str], start: str)` on Enter, double-click or "Review all".
- The count is refreshed with the hub's normal refresh, not on a timer of its own, and the call is made off the UI thread.

- [ ] **Step 1: Write the failing tests.** `test_to_review_is_hidden_without_review_rights` (a project in enforced mode where the person is an artist). `test_to_review_lists_days_and_rows_in_queue_order`. `test_count_is_plain_grey_and_hidden_at_zero`. `test_selecting_a_row_selects_the_version`. `test_enter_asks_for_the_review_window_with_the_days_queue`. `test_switching_back_to_all_restores_the_open_nodes`.
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** **Step 4: Run; expect PASS**, plus `pytest -q hub/pytests/test_hub_tasks.py`.
- [ ] **Step 5: Commit** — `"Hub: To review"`

---

### Task 11: The drawing canvas and the review window

**Files:**
- Create: `hub/tik_manager5_hub/views/draw_canvas.py`, `hub/tik_manager5_hub/views/review_window.py`
- Modify: `hub/tik_manager5_hub/actions.py` (open the window from `review_requested` of the tree and details panels)
- Test: `hub/pytests/test_hub_draw_canvas.py`, `hub/pytests/test_hub_review_window.py` (new)

**Interfaces:**
- Consumes: Task 6 `FrameStore`; `reviews.get`, `reviews.note`, `reviews.resolve`, `reviews.decide`.
- Produces `class DrawCanvas(QWidget)`:
  - `COLOURS = ("#e5484d", "#f2f2f2", "#46a758", "#3e63dd", "#111111")` (none orange, cyan or yellow), `TOOLS` as the engine's plus `"eraser"`.
  - `set_image(image: QImage | None)`, `set_tool(name: str)`, `set_colour(hex: str)`, `strokes() -> list[dict]` (engine shape, coordinates 0..1 of the picture, not of the widget), `set_strokes(list[dict], *, editable: bool)`, `clear()`, `undo()`, `burned() -> QImage` (the picture at its own size with the strokes painted), signal `changed`.
  - The picture keeps its aspect ratio, letterboxed; strokes map through that rectangle. The eraser removes the whole stroke under it.
- Produces `class ReviewWindow(QWidget)` (a top-level window, `Qt.Window`, parented to the main window):
  - `__init__(self, main, version_ids: list[str], start: str | None = None)`; `show_version(version_id: str)`; `go_to_note(note_id: str)`; `next()`, `previous()`.
  - Left: the queue rows with the state word from Task 8's `review_words`. Centre: `DrawCanvas`, frame bar (a slider with a tick mark per noted frame), frame label (the `frame_label` number), camera menu when the review has several media entries, tools row. Right: notes (this review first, then "From v012" groups of the work's open notes), the note box (Ctrl+Enter saves text plus the current strokes plus `burned()` written to a temp PNG and sent as `image_path`, tied to the frame shown), then one optional line, "Task done" tick (shown when the person may mark the task done), Retake, Approve. Approve and Retake are disabled with a tooltip when `may_decide` is false.
  - Keys: Space play/stop, Left/Right one frame, Home/End, Up/Down between notes, Ctrl+Z undo stroke, N and P next and previous in the queue.
  - Playing flips cached frames with a `QTimer` at the entry's `fps` (24 when null); `FrameStore.ensure` runs on a worker thread and a frame that is not cached yet shows the nearest cached one with a thin busy line, never a wrong frame number.
  - Stills and sequences Qt can read are loaded directly. `media[i]["exists"]` false: the canvas shows "The preview file is missing." and notes still work without a frame. `FrameStore.available()` false: stills only plus the line "ffmpeg was not found" with a link that opens Settings > Preview.
  - After a decision the window moves to the next row; at the end it says "Nothing left to review." and stays open.
  - Retake with no note and no line shows the engine's "Say what to change." under the line field and keeps the window where it is.

- [ ] **Step 1: Write the failing canvas tests.** `test_pen_stroke_is_stored_in_picture_coordinates` (640x360 image in an 800x600 widget; drag across the letterboxed picture; all points within 0..1; first point x near the drag start mapped through the rectangle, within 0.01). `test_strokes_round_trip`. `test_eraser_removes_the_whole_stroke`. `test_undo`. `test_burned_is_the_picture_size_and_differs_from_the_plain_picture`. `test_read_only_strokes_cannot_be_erased`.
- [ ] **Step 2: Run; expect FAIL. Implement `DrawCanvas`. Run; expect PASS. Commit** — `"Hub: drawing canvas for review notes"`
- [ ] **Step 3: Write the failing window tests** (frames faked with a `FrameStore` whose `extract_frames` writes solid-colour JPEGs): `test_window_opens_on_the_first_row_and_lists_its_notes`. `test_right_key_steps_one_frame_and_the_label_follows`. `test_ctrl_enter_saves_a_note_on_the_shown_frame_with_drawing_and_picture` (the note's `media_frame`, `strokes` and an `image` file that exists). `test_clicking_a_note_jumps_to_its_frame_and_shows_its_drawing`. `test_approve_moves_to_the_next_row`. `test_retake_without_a_reason_says_what_to_change`. `test_missing_movie_says_so_and_notes_still_work`. `test_no_ffmpeg_shows_stills_and_the_settings_link`. `test_buttons_disabled_without_the_right`. `test_several_cameras_show_a_menu_and_notes_keep_their_media`.
- [ ] **Step 4: Run; expect FAIL. Implement `ReviewWindow` and its opening from the tree and details panels. Run; expect PASS.**
- [ ] **Step 5: Commit** — `"Hub: the review window"`

---

### Task 12: Send to Review from every DCC menu

**Files:**
- Modify: `bridge/tik_bridge/actions.py` (menu table), `bridge/tik_bridge/hub_attach.py` (`DIALOGS`), `hub/tik_manager5_hub/scene_dialogs.py` (`DIALOGS`, `run_scene_dialog`), `hub/tik_manager5_hub/app.py` (`--dialog` choices), any per-DCC menu file that lists items by hand (grep "Publish Scene" under `bridge/tik_bridge`)
- Test: `tests/bridge/` (the menu table test), `hub/pytests/test_hub_scene_dialogs.py` (or the file that tests `--dialog publish`)

**Interfaces:**
- Consumes: Task 9 `MainWindow.send_to_review`.
- Produces: menu item "Send to Review" after "Publish Scene" in every DCC menu; `hub_attach.DIALOGS["send_to_review"] = "review"`; `scene_dialogs.DIALOGS["review"] = "send_to_review"`; `tik-hub --dialog review --runtime-dir DIR [PROJECT_ROOT]`.
- The dialog-only process resolves the open scene's work version the way `--dialog publish` resolves its work. If the scene is not a work version: it says "Save the scene as a work first." and closes. If the scene has unsaved changes: the dialog shows "The scene has changes that are not in v012." with a "New Version first" button that runs the New Version dialog and then returns to Send with the new version. With no preview: a "Create Preview first" button beside Send that runs Create Preview and returns.

- [ ] **Step 1: Write the failing tests.** Bridge: the menu table has "Send to Review" directly after "Publish Scene", and `DIALOGS` maps it. Hub: `test_dialog_review_sends_the_open_scenes_version` (with `fake_maya`), `test_dialog_review_offers_new_version_when_the_scene_is_dirty`, `test_dialog_review_without_a_work_says_so`. Py3.9 compile check stays green: `python3.9 -m compileall -q bridge src` if a 3.9 is on the machine, else the CI job covers it.
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** **Step 4: Run; expect PASS**, plus `pytest -q tests/bridge`.
- [ ] **Step 5: Commit** — `"DCC menus: Send to Review opens the hub's dialog"`

---

### Task 13: Whole-branch verification

**Files:** none new, except captures under the project files and a short "Review" page stub listed in the follow-up.

- [ ] **Step 1:** `ruff check . && ruff format --check .`: clean.
- [ ] **Step 2:** `pytest -q` and `pytest -q hub/pytests`: all pass. Record the counts.
- [ ] **Step 3:** `python hub/tools/bench_hub.py` on this branch and on `main` (same machine, three runs each): warm open on the branch is within noise of `main`. If not, find the eager import and make it lazy.
- [ ] **Step 4:** Run the hub under Xvfb on a sample project with a real ffmpeg-made movie; walk the loop as two people (John Smith sends, Jane Doe reviews): send, To review, window, draw, note, Retake, notes on the version, New Version ticking a note, send again, Approve. Capture each screen at device scale 2. These are the real captures for the pull request and for the user guide follow-up.
- [ ] **Step 5:** Real DCC check on Arda's PC through Remote Control, in a temporary git worktree (never checkout in `D:\dev\tik-manager5`): Maya 2027 menu shows "Send to Review" after "Publish Scene"; it opens the dialog over Maya with no console window; sending works; the dirty-scene path offers New Version. Ask before running any delete command there.
- [ ] **Step 6:** Mark the pull request ready with the captures, the test counts and what the Maya check showed. After merge: the documentation follow-up (`docs/maintaining/documentation.md`), a "Review" page in the user guide with the captures.
