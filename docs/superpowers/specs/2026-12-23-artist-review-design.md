# Artist review (TM5-200)

Status: proposed 2026-12-23, waiting for Arda's approval. Nothing is built until he
approves this document. Decided by Arda: the approach (section 4). Everything marked
**my call** is Claude's choice and can be overruled by its number.

Research behind it (255 links, each marked verified or not) is kept outside the
repository in the project files under `review-research/`; the report and four mock-ups
of the screens are at https://claude.ai/artifact/UYgLVW5wD7LUpvx79dQC5d. The mock-ups
are drawings of the proposal, not captures of working code.

## 1. Why

Arda, 2026-12-23: review "is the next step of making a preview. It needs to be well
integrated into the TM, and artists and supervisors should be able to use it almost
instinctively. [...] This is something we shouldn't reinvent."

Today TM5 can make a preview (`engine/previews.py`, a `preview` annotation on a work
version or publish version) and can mark a task "Review" (`engine/tasks.py`). Nothing
joins the two. Nobody is asked to look at a preview, a note typed on a version is one
value with no frame, no drawing and no answer, and "Review" never becomes "approved"
or "do it again" on the version that was looked at. Teams without a production tracker
do this in chat and screenshots. TM4 had no review feature either, so there is no TM4
behaviour to keep.

Every review tool studied (Kitsu, Flow, ftrack, SyncSketch, Frame.io, RV, xStudio,
DJV, Prism, AYON) runs the same loop, and artists already know it:

1. An artist submits one version with a movie, one line of text and a status.
2. It lands in a reviewer's queue, usually grouped by day ("dailies").
3. The reviewer steps through frames, draws on them and writes notes tied to a frame.
4. The reviewer decides on that version: approve, or retake.
5. The artist gets the notes as a list to tick off.
6. The next version is compared with the last one.

This design is that loop, inside TM5, with TM5's own records.

## 2. Goals, non-goals, anti-goals

Goals:

- **G1.** Sending a version for review is one action from the hub and from every DCC
  menu, and a tick box in Create Preview and Publish Scene.
- **G2.** A reviewer sees what waits for them in one list and reviews it in one window:
  watch, step frames, draw, note, decide. No set-up, no account, no tracker, no server.
- **G3.** The decision and the notes live on the version they were made about, for
  good. The artist sees them on that version as a checklist and says which notes a new
  version answers.
- **G4.** Works with nothing else installed. ffmpeg (already used for previews) makes
  it better; without it, stills still work.
- **G5.** Projects linked to Kitsu, Flow or ftrack keep the tracker as the place where
  statuses are decided; notes go both ways.
- **G6.** Outside players (DJV, OpenRV, xStudio) are one click away for what TM5's own
  window does not do (EXR, colour-managed playback, long edits).

Non-goals (not in this design; some are later tickets):

- A player that replaces RV. No EXR decoding, no OCIO, no stereo, no audio mixing.
- A web page, a server, client log-ins, live synced sessions.
- Hand-made named playlists. The queue groups by day by itself (see C9).
- The activity feed of TM5-62. This design delivers that ticket's review queue; the
  feed stays there.
- Showing drawings inside a DCC viewport.

Anti-goals (it has failed if any of these is true, even if it works):

- Review becomes a gate. Nothing in this design stops an artist saving, making a new
  version or publishing.
- A second user interface appears inside a DCC, or a second app next to the hub.
- The hub opens slower, or the main window gets busier for someone who never reviews.
- An artist has to learn a word that Kitsu, Flow or ftrack users would not recognise.
- Reviewing needs a paid product.

## 3. Constraints

From `CLAUDE.md` and Arda's standing rules; the builder must not trade these away.

- Engine (`src/tik_manager5`): Python 3.9, standard library only, no Qt, no DCC module.
- Records are write-once. No `update` on the store port. Change goes in annotations.
- Never order by wall clock across machines. Times are shown, never sorted on across
  actors (see 5.5).
- Every store still passes `tests/store_contract.py`.
- One hub. DCC menu items open the hub's own dialog in a dialog-only process
  (`hub/tik_manager5_hub/scene_dialogs.py`, `tik-hub --dialog`), never a DCC-side UI.
- Lightweight above all: review code and any media code load only when a review screen
  is opened. Hub open time measured with `hub/tools/bench_hub.py` must not get worse.
- Look: Workbench (flat panes, 2px corners, neutral greys, no pills or cards). Orange
  means works, cyan means publish, bright yellow means "this list is filtered". Review
  colours use none of the three.
- Terms: project, subproject, task, category, work, work version, publish, publish
  version. New words in this design: review, note, Approve, Retake, Send to Review.
- No GPL code in the product (so no libmpv default build, no OpenReviewIO, no stock
  PyAV wheel). ffmpeg stays an outside program found by `tik_manager5.media.find_ffmpeg`.
- Placeholder names in tests, docs and examples: John Smith, Jane Doe.
- Each pull request is followed by its documentation check
  (`docs/maintaining/documentation.md`).

## 4. Approaches

Three ways were put to Arda on 2026-12-23.

- **A. Review window inside TM5 (picked).** TM5 gets its own small window with
  drawing, notes, Approve and Retake. Trackers and outside players connect to it as
  extras. Costs the most to build. It is the only one that works with no tracker and
  nothing extra installed, and it gives one place for notes whatever is connected.
- **B. External tools only.** TM5 sends versions out and collects notes; watching and
  drawing happen in DJV, RV, Kitsu or Frame.io. Cheap, but every team has to install
  and set up a player, and there is no standard that carries drawings between tools:
  only text, frame number, author and a flattened picture travel. The ASWF review
  proposals are still wiki pages and OpenReviewIO is GPL and unmaintained since 2021.
- **C. Only with a linked tracker.** Least to build, and nothing for the teams TM is
  mostly for: small ones with no tracker.

Arda picked A: "Review window inside TM5". B's connectors survive as phase 3 extras.

## 5. Records

All of it is new write-once records plus annotations. Nothing existing changes shape.

### 5.1 New kinds (`core/records.py` `KINDS`)

| Kind | Parent | Body |
|---|---|---|
| `review` | the work version or publish version sent | `note` (the sender's one line), `media_from` (`preview`, `publish`, `work_version` or `thumbnail`, see 5.6), `preview` (id of the `preview` annotation used, or null), `media` (list of `{path, role, sha256, size, first_frame, last_frame, frames, fps}`, one entry per movie, sequence or still, see 5.6), `reviewers` (principal ids, may be empty), `open_notes` (ids of earlier notes the sender ticked as answered, see 5.3) |
| `review_note` | the `review` | `text`, `media` (which entry of the review's `media` list, 0-based; null for a note on the whole version), `media_frame` (0-based frame inside that entry; null for a still or the whole version), `media_frame_to` (null, or the last frame of a range), `frame` (the scene frame number shown to people, see 5.6), `strokes` (vector drawing, see 5.4, or null), `image` (`{path, sha256, size}` of the frame with the drawing burnt in, or null), `reply_to` (id of the note this answers, or null) |

Both are created the way `Projects.create_assignment` creates an `assignment`
(`engine/project.py`): authorize, check the lock, `Record.new(kind, parent, actor, body)`.
An older TM5 that meets these kinds skips and counts them (`Record.from_dict` raises
`SchemaTooNew` for an unknown kind), so a mixed team does not break; it just does not
see reviews until it updates. One visible difference: an older TM5 shows a task whose
status is the new `retake` (6.3) as Not started, because `task_status()` and the hub's
`status_of()` fall back for a status they do not know. That is accepted; the release
note says to update together.

### 5.2 New annotation fields (`core/annotations.py`)

| Field | On | Value |
|---|---|---|
| `review` | a work version or publish version | `{state, review, note}`: `state` is `in_review`, `approved`, `retake` or `withdrawn`; `review` is the id of the `review` record it is about; `note` is the decider's one line |
| `resolved` | a `review_note` | `{by}`: `by` is the id of the version that answers the note, or null when ticked by hand; `false` reopens it |

The `review` field is reserved (`RESERVED_ANNOTATION_FIELDS`): only the review
functions write it. Because it is an annotation, the existing rule applies with no new
machinery: the latest change wins by `supersedes`, two people deciding at once on
machines that have not met show up as a conflict the existing way, and who decided and
when are the annotation's own `created_by` and time.

A version's review state is read with the index's ordinary value lookup. A version
with no `review` annotation was never sent. Notes are deleted with the existing
`deleted` annotation (who may: 6.1); their text is never edited (write a reply or a
new note).

### 5.3 Open notes travel with the work

A note is open until it has a `resolved` annotation. Replies are never counted: only
a note with no `reply_to` is a thing to do. "The open notes of a work" are the open
notes under every review of every version of that work, and of the publish versions
made from it. New Version, Publish Scene and Send to Review show that list with a tick
box per note. Ticking writes `resolved: {by: <new version>}` once the new version
exists. Nothing is ticked for the artist.

Approve closes what is left: it writes `resolved: {by: <the approved version>}` on
every still-open note of that work, on the approved version and earlier ones. An
approval says the notes are dealt with, and without this an approved work would show
"2 open notes" for ever. (**C16**)

### 5.4 Drawings

`strokes` is a list of `{id, tool, colour, width, points}`: `tool` is `pen`, `arrow`,
`box`, `circle` or `text` (with `text`); `points` are x, y pairs from 0 to 1 across
the picture, so a drawing fits any size of the same frame; `width` is a fraction of
the picture height. The eraser removes whole strokes before saving; nothing erased is
stored. Kitsu stores drawings the same way (vector, per frame), which keeps the phase 3
mapping simple.

`image` is the frame with the drawing burnt in, a PNG written once into a `reviews`
folder beside the version's preview folders (`engine/previews.py`
`new_preview_folder` is the model), named by the note's id. It is what the artist sees
with no player at all, what a tracker receives, and what survives any future change to
`strokes`. Like previews today it is always written under the project root; when
previews come under the local-work policy (M11 in `docs/design/local-work.md`, not
built yet), these files follow the same rule.

### 5.6 What is sent, and how frames are numbered

What the reviewer watches is fixed when the version is sent and copied into the
review's `media` list, so a later preview never changes what a note was about.
(**C14**)

- A work version: the `preview` annotation chosen in the Send dialog (the newest by
  default). One Create Preview run can hold one movie per camera; all of them go, one
  `media` entry each, and the window has a camera menu. `media_from` is `preview`.
- A publish version: nothing writes a `preview` annotation on a publish today. Its
  package elements marked as previews (`body.previews`, `engine/publishing.py`) go
  first (`publish`); if it has none, the newest preview of the work version it was
  made from, `work_version_id` (`work_version`).
- Neither: the thumbnail, as one still (`thumbnail`).

Frame numbers. A note's truth is `media` plus `media_frame`: entry N of the list,
frame M of that file, counted from 0. That never depends on anything else. `frame` is
the number shown to people, worked out once when the note is written:

- `first_frame` and `last_frame` of a media entry come from the preview's `settings`
  (`start_frame`, `end_frame`, rounded to whole frames) when there are any; otherwise
  `first_frame` is 1.
- `frames` (how many frames the file has) and `fps` are read from the file with ffmpeg
  when the version is sent. With no ffmpeg both are null, the entry is treated as a
  still, and notes on it carry no frame.
- `frame` is `first_frame + media_frame` when `frames` equals
  `last_frame - first_frame + 1`. When it does not (a preview made on twos, a cut
  range), `frame` is spread evenly between `first_frame` and `last_frame` and rounded.
  The window shows the same number the note stores.

### 5.5 Order without clocks

- The state of a version: the `review` annotation's `supersedes` chain.
- Notes inside one review: by `frame`, then by author and that author's sequence.
  Replies sit under the note they answer.
- The queue: grouped by the day the sender's machine wrote on the `review` record,
  which is display only, and inside a day by the tree (subproject path, task, category,
  work, version number). Never by time.

## 6. Rules

### 6.1 Who may do what (`engine/auth.py` `ACTIONS`)

| Action | Needs |
|---|---|
| Send a version you authored, or withdraw it (`review_own`) | `write_work_versions` |
| Send someone else's version (`create_review`) | `review` |
| Write a note, draw, Approve, Retake (`create_review_note`, `annotate.review`) | `review` |
| Reply to a note on your own version (`review_note_own`) | `write_work_versions` |
| Tick a note on your own work as answered (`resolved_own`) | `write_work_versions` |
| Tick or reopen any note (`annotate.resolved`) | `review` |
| Delete a note you wrote (`review_note_delete_own`) | what writing it needed |
| Delete anyone's note | `create_structure`, as for other records today |

The owner rules go through `Projects._owner_action` as `note_own` and
`task_status_own` do. `review` already exists as a capability (the lead and supervisor
presets hold it, `engine/roles.py`); no new capability is added.

Locks: a review is refused only where saving a work version there would be refused (a
project locked to another studio, a seat outside its subtree). A task that a tracker
owns is **not** locked for review. Until phase 3 a review on such a task works fully
inside TM5; only the task status is left alone (6.3) and nothing is sent to the
tracker. (**C17**)

Projects where everybody may do everything (access mode `open`, or no studio): there
everyone holds `review`, so everyone can review, which is what a small team wants.
The "For" list is `assignable_people(engine)` (`engine/tasks.py`), the same people a
task can be assigned to. (**C15**)

### 6.2 Deciding

- **Approve** writes `review: {state: approved}` on the version. It needs no note.
- **Retake** writes `review: {state: retake}`. It needs at least one note in the review
  or a line of text; a retake that says nothing is refused with "Say what to change."
  (**C5**)
- Nobody approves their own version, unless the project setting
  `review.self_approve` is on (off by default; a one-person project turns it on).
  With it on, your own versions also appear in your To review list. (**C6**)
- A decision can be changed: decide again. The earlier one stays in the history.
- A version sent again after a retake or an approval starts a new `review` record. A
  version that is already `in_review` is not sent twice: the open review is returned.

### 6.3 Task status

`TASK_STATUSES` becomes `not_started, in_progress, review, retake, done`. Labelled
"Retake". `MINE_ORDER` in the hub's My tasks becomes retake, in progress, review, not
started, done, so what needs redoing is on top. (**C2**)

The task follows the review only in directions that cannot surprise anyone, and only
when the person acting is already allowed to move that task that way
(`_may_set_status`); otherwise the task is left alone and the review still succeeds:

- Send to Review: the task goes to Review if it was not started, in progress or retake.
- Retake: the task goes to Retake.
- Approve: the task is left alone, because a task holds several categories and one
  approved model does not finish a character. The Approve button has a "Task done" tick
  box beside it, off each time, shown to people who may mark the task done. (**C7**)

On a task owned by a tracker, TM5 never writes the status (as today); see section 9.

### 6.4 Publish versions

Any work version or publish version can be sent. (**C1**) Approving a publish version
can also promote it: project setting `review.approve_promotes`, off by default. When
on, and the reviewer holds `promote`, Approve calls
`Engine.promote_publish_version(id, reason)`; a reviewer without `promote` approves
and the version is not promoted, with one line saying so. (**C3**)

Review never blocks. Publish Scene on a work version with open notes shows one quiet
line, "2 open notes on this work", and the tick boxes of 5.3. (**C8**)

## 7. What people see

Mock-ups 1 to 4 in the report show these four screens. Where a mock-up and this text
differ, the text wins: the mock-ups show three pen colours (five here), one pre-ticked
"Answers 2 open notes" box (a tick per note here, none pre-ticked), and Compare and
"Open in DJV" in the window, which arrive in phases 2 and 3.

### 7.1 Send to Review (artist)

- **Where:** a "Send to Review" item in every DCC menu after Publish Scene
  (`bridge/tik_bridge/actions.py` menu table, `hub_attach.DIALOGS`, a new
  `review` entry in `scene_dialogs.DIALOGS`, `tik-hub --dialog review`); the same item
  on a version's right-click menu and in the details panel's ▾ menu in the hub; a
  "Send to Review" tick box in Create Preview and in Publish Scene. Create Preview
  makes no version: ticked, it sends the open scene's work version with the preview
  just made, and its Label is the line. Publish Scene sends the publish version it
  makes, with the publish note as the line.
- **The dialog:** the version's name and thumbnail; which preview goes (the newest by
  default, a menu when there are several); one line of text; "For" (people with
  `review` on this task, empty means all of them); the open notes of the work with
  tick boxes; Send. From a DCC with no preview on the version, the dialog offers
  "Create Preview first" beside Send; sending without one sends the thumbnail and says
  "No preview: reviewers will see the thumbnail."
- From a DCC the scene is not saved or versioned by this action. It sends the work
  version the open scene is at; if the scene has unsaved changes the dialog says so
  and offers New Version first.

### 7.2 To review (reviewer)

A third choice beside All | My tasks in the tree panel
(`hub/tik_manager5_hub/views/tree_panel.py`): **To review**, with a plain grey count.
It is shown only to someone who holds `review` somewhere in the project (in an open
project that is everyone; the choice is one word wide and shows no number at zero).
It lists versions whose state is `in_review`, that the person may review and did not
author, grouped by day, the ones that name them first. (**C4**, **C9**) A row shows thumbnail,
task path, version, sender and the one line. Selecting a row shows the version in the
ordinary details panel. Enter, double-click or the panel's "Review" button opens the
review window. "Review all" on a day opens the window with that day as its queue.

The count comes from the per-machine cache, not from a walk over records, and the list
must open at once on the stress project (V:\tik_stress, hundreds of versions a work).

### 7.3 The review window

One ordinary top-level hub window, opened on demand, parented like other hub windows.

- **Left:** the queue it was opened with. Each row carries its state as a word
  (In review, Approved, Retake). Next and previous move through it.
- **Centre:** the picture, a frame bar with a tick on every frame that has a note, the
  frame number as the artist's DCC shows it, and the tools: pen, arrow, box, circle,
  text, eraser, five colours, undo.
- **Right:** the notes of this review, newest version first, with earlier versions'
  open notes folded under "From v012". A note shows author, frame, text and a small
  picture when it has a drawing. Click a note: the picture jumps to its frame and
  shows its drawing. A text box at the bottom: typing while a frame is shown ties the
  note to that frame; Ctrl+Enter saves it with whatever is drawn.
- **Bottom right:** Retake and Approve, with one optional line. After a decision the
  window moves to the next row.
- **Keys:** Space plays, Left and Right step a frame, Home and End jump, Up and Down
  move between notes. The rest is the builder's, following RV and DJV where they agree.
- **Compare (phase 2):** "Compare with v012" flips between or sets side by side the
  same frame of this version and the previous one that was reviewed.
- **Open in:** a menu with the viewer from Settings > Viewers (`actions.view_file`) and,
  when installed, DJV, OpenRV and xStudio (phase 3).

What it plays: the review's movie; else its image sequence when Qt can read the
format; else the thumbnail as a still. Frame accuracy is a rule: the frame on screen
is the frame the note records. QMediaPlayer is not frame accurate, so frames are
pulled out with ffmpeg into a size-capped folder in the per-machine cache and shown as
pictures. Phase 1 steps and flips through those frames; sound and smooth playback come
in phase 2. With no ffmpeg the window shows stills and thumbnails, says "ffmpeg was
not found" with the link to Settings > Preview, and everything else works.

### 7.4 Notes come back (artist)

- The version row shows its state as a quiet word and count: "↩ 2 notes", "In review",
  "Approved". Colours come from the task status palette (`theme.py`, `task_review`,
  `task_done`, a new `task_retake`); none is orange, cyan or yellow.
- The details panel of a reviewed version gets a "Review" block: the decision line
  (who, what, their one line) and the notes as a checklist with their pictures. Click
  a note to open the review window at that frame. The artist can reply and tick.
- My tasks puts Retake on top (6.3).
- New Version and Publish Scene show the open notes with tick boxes (5.3).
- Phase 2: with a DCC attached, a note's "Go to frame" sets the DCC's current frame.

## 8. Where it goes in the code

| Part | Place |
|---|---|
| Rules and queries | new `src/tik_manager5/engine/reviews.py`: send, withdraw, note, reply, resolve, decide, `reviews_of(version)`, `open_notes(work)`, `queue(principal)`; thin methods on `Engine` |
| Kinds, fields, actions | `core/records.py`, `core/annotations.py`, `engine/auth.py`, `engine/project.py` (`_owner_action`), `engine/tasks.py` (the `retake` status) |
| Frames from a movie | `src/tik_manager5/media.py`: a function beside `sequence_to_video` that pulls frames with ffmpeg; same error type and no-window rule |
| Settings | `core/settings.py`: project settings `review.self_approve`, `review.approve_promotes` |
| Sidecar | new `sidecar/reviews.py`: `reviews.send`, `reviews.withdraw`, `reviews.queue`, `reviews.get`, `reviews.note`, `reviews.resolve`, `reviews.decide`, named and shaped like `sidecar/tasks.py` |
| Command line | `tik review list`, `show`, `send`, `approve`, `retake`: a new module in `src/tik_manager5/commands/`, dispatched from `cli.py` like the others, so the loop can be driven and tested with no hub (**C10**) |
| Hub | new `views/review_window.py` and drawing widget; `tree_panel.py` (To review), `task_status.py` (Retake), `details_panel.py` (Review block, row words), `actions.py` (send, tick boxes in Create Preview and Publish Scene), `scene_dialogs.py`, and `app.py`, whose `--dialog` choices are fixed to `publish` and `increment` today |
| Bridge | `bridge/tik_bridge/actions.py` menu table and `hub_attach.DIALOGS`: one new item, Python 3.9 syntax |
| Documents | `docs/source/developers_guide/schema.md` (kinds, fields, statuses) in the same pull request as the engine change; the user guide gets a "Review" page with real captures in the follow-up |

Tests: engine rules and both new kinds in unit tests, including two actors deciding at
once and an old reader meeting the new kinds; the store contract run unchanged; hub
tests for the queue, the window and the dialogs; one real-DCC check of the menu item
(Maya on Arda's PC through Remote Control) before phase 1 is called done.

## 9. Trackers and outside tools (phase 3 and later)

Each of these gets a short design of its own before it is built. What is fixed here:

- **Linked tracker:** the tracker owns the status; TM5 does not write task status
  there (as today). Send to Review posts the version, the line and the movie through
  the existing push (`trackers/push.py`) with the tracker's "feedback request" status.
  TM5 notes are posted as comments with their burnt-in picture; tracker comments and
  drawings are pulled in as `review_note` records written on behalf of their author.
  Statuses are matched by meaning, not name: Kitsu's `is_feedback_request`,
  `is_retake`, `is_done` flags, and the equivalent lists for Flow and ftrack. (**C11**)
  Kitsu first (its API is free and complete), then Flow and ftrack. `TrackerPort`
  grows two optional methods for this; adapters that lack them keep working.
- **Outside players:** "Open in DJV / OpenRV / xStudio" starts the player on the
  review's media. Reading notes back: DJV's `.djvr` review file, xStudio's notes
  export. OpenRV only opens (no read-back in the first step).
- **Review package** (the first route for clients and anyone without TM5, **C12**): a
  folder with the movies (burn-in of name, version and frame) and a notes file; a
  matching "Import notes" reads DJV, xStudio and Frame.io exports. No server.
- **Frame.io** (V4 API only) after the package. **SyncSketch** (TM5-61) last: its API
  is Enterprise only. (**C13**)
- **External seats:** the inbox's accept and reject screen opens the same review
  window; a rejection carries the notes back to the seat. Designed with the hub Inbox
  screen, not here.

## 10. Build order

Each phase is its own plan and its own pull requests. The plan written after this
design is approved covers phase 1 only.

1. **The loop.** Records, rules, Retake status, Send to Review (hub, DCC menu, tick
   boxes), To review, the review window with frame stepping, drawing and notes,
   Approve and Retake, notes on the version, ticks in New Version and Publish Scene,
   `tik review`.
2. **Comfort.** Smooth playback with sound, compare with the previous version,
   "Go to frame" in the DCC, burn-ins on previews, "Review all" polish.
3. **Connections.** Kitsu both ways, then Flow and ftrack; Open in DJV, OpenRV,
   xStudio and notes read-back.
4. **Outside the studio.** Review package out and in, then Frame.io, external seats.

Later, each its own ticket: SyncSketch, drawings in the DCC viewport, live sessions.

## 11. Claude's calls, for Arda to overrule by number

| # | Call | Why |
|---|---|---|
| C1 | Both work versions and publish versions can be sent | Animation and lighting are reviewed on work versions; assets often on publishes |
| C2 | Add one status, Retake; keep Review and Done as they are | The one word every tracker has that TM5 lacks |
| C3 | Approve can promote a publish version; setting, off by default | Useful for small teams, surprising if it happened unasked |
| C4 | A request is seen by everyone with `review` there; named people see it first | No routing to set up; naming stays optional |
| C5 | Retake needs a note or a line | A retake with no reason sends the artist to chat |
| C6 | Nobody approves their own version unless the project allows it | The usual rule; one-person projects switch it on |
| C7 | Approve does not mark the task done by itself; a tick box does | A task holds several categories |
| C8 | Review never blocks saving, versioning or publishing | Lightweight; a gate would be a different product |
| C9 | The queue groups by day by itself; no named playlists yet | Dailies with nothing to manage |
| C10 | A small `tik review` command | Engine first, testable with no hub |
| C11 | With a tracker linked, the tracker owns status, notes go both ways | Matches decision 0005; one source of truth |
| C12 | First route for clients: a review package, no server | Works for everyone, costs nothing |
| C13 | Keep SyncSketch (TM5-61), build it last | API needs their Enterprise plan |
| C14 | A publish version is reviewed on its own preview elements, else on its work version's preview, else on its thumbnail | Publishes carry no preview record of their own today |
| C15 | In an open project everyone can review and everyone sees To review | Small teams have no roles to set up |
| C16 | Approve closes the notes still open on that work | Approved means dealt with |
| C17 | On a task a tracker owns, review works inside TM5 from phase 1; only the status is left alone | Tracker studios should not wait for phase 3 |

## 12. Left to the builder

- How the cache answers "which versions are `in_review` for this person" without a
  walk, and how the per-machine frame cache is laid out, capped and cleaned.
- The playback mechanism of phase 2, within section 3 and the frame accuracy rule.
- Widget structure, exact key map, pen widths, the five colours, stroke smoothing.
- File names inside the `reviews` folder and whether large `strokes` move to a file.
- The words of error and empty states, in the hub's existing short style.
- How `tik review` prints.

## 13. What changed while building phase 1

Decisions taken during the build where this document, the plan or a review left a choice. Where one differs from the text above, this section is what the code does. Each can be changed; the cost is small unless said.

**Rules**

- **Who may tick a note without `review` (6.1).** Anyone who may save versions of that work, not only the version's author: a work can be taken over, and the next version's maker is shown the work's open notes.
- **Deleting your own note (6.1).** Allowed with whatever let you write it: `review` for a top-level note, or the right to save versions for a reply on your own version.
- **What Approve closes (C16).** "Earlier" is counted in work version numbers across both streams; a publish version stands at the number of the work version it was made from.
- **Omitted works.** A version of an omitted work can still be sent and reviewed; only the studio lock and a seat's subtree refuse.
- **Several cameras (5.6).** A preview run's image sequence is sent when no movie of that run carries its name, so a camera whose conversion failed still goes.
- **Permanent delete.** The `review` and `review_note` records stay, as a purged version's annotations do (the store never deletes); their pictures and folder go, and the queue and open notes skip the version.
- **Counting notes.** A version's count covers every review of it, so open notes from an earlier send stay visible; earlier reviews show their notes.

**What the sidecar says**

- `reviews.decide` also returns `promotion`: `promoted`, `already`, `not_promoted` or null. The hub and `tik review` print section 6.4's line on `not_promoted`.
- `reviews.get` returns `may_decide` and `may_mark_done`, both worked out by the engine's own rules.
- `reviews.queue` rows carry `at` (when the review was sent) instead of a day; each reader makes its own local day for the headings. The order is still the engine's. The answer also says whether the person may review, which is what shows or hides "To review".
- A DCC's Create Preview answers with the version and preview it made, and the hub sends exactly those. An older add-on gets the preview made and the line "Made a preview. Not sent to review: update Tik Manager in this DCC."

**What people see**

- **To review rows (7.2).** Line 1 is the work's name and the version; the tree path is in the tooltip. The path cut the name off at the default width.
- **The window's list (7.3).** Opened from "To review" (a double-click, Enter, or the details' Review button there), the window holds the whole queue, starting at the picked row. Opened from the other lists it holds that one version. "Nothing left to review." shows only when nothing else waits for this person, whichever way the window was opened.
- **Sent by a tick.** After Create Preview or Publish Scene with "Send to Review" ticked, the status line ends with "Sent for review."
- **An unsaved note (7.3).** Approve and Retake first save a note that is typed or drawn on the shown frame. Closing the window, the project or the hub with something unsaved asks once. There is an "Add note" button beside the box; Ctrl+Enter still works.
- **Drawing and typing stop playback**, and the picture is not swapped under an open stroke or text field.
- **Image sequences and stills** load off the window's thread like movies do; an unreadable frame says "This frame cannot be read." and playback skips it.
- **Colours.** The dark theme's Retake red is lighter than planned so small text reaches 4.5:1. "↩ answered" turns grey once every note of a retake is answered.
- **Conflicts.** Two people deciding at once show in Resolve Conflict in words ("Approved", "Retake: too fast"); two ticks that agree are not a conflict.

**Known limits of phase 1**

- **Long movies.** Frames are decoded from the movie's start, so jumping or playing deep into a movie of thousands of frames is slower than real time (measured on 3,600 frames at 720p: first frame 0.2 s, a jump to the middle 1.7 s, play at frame 3,000 about 16 of 24 fps). Shot-length previews hold real time. Phase 2 owns this.
- **A very large backlog.** Reading the queue costs about a third of a millisecond per waiting version (about 105 ms at 300), off the window's thread.
- **Not tried in a real DCC yet**, and not on Windows or macOS beyond the automatic checks.

**Open, for Arda**

- A reviewer of a re-sent version sees only the notes still open, not the ones the artist ticked as answered. Showing those, folded, would let the reviewer check the fixes.
- "Open in viewer" from the review window (section 7.3 does not say which phase).
- Cinema 4D's menu command reuses plugin id 1066300; a newly registered id would be cleaner.
- The shelf icon for Send to Review is a placeholder drawing.
