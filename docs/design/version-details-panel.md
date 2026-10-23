# Version details panel (TM5-181)

Status: proposed 2026-10-22, waiting for Arda's approval. Mockups: the "Round 2" page of
https://claude.ai/artifact/XHMjaA8n96XxfJ3bzsiH3P (the "Today" boards there are today's
panel, drawn with Maya attached, for comparison).

## Why

The right-hand panel of the hub (`hub/tik_manager5_hub/views/details_panel.py`) shows
every field and action at once. With Maya attached, a publish version runs to about 1.5
screen heights: four buttons in one row, two more rows of buttons, View/Copy on every
element, the whole validation list and the inputs list. Artists lose the actions they
need among the ones they rarely use.

Arda's rules for the redesign:

- Fewer words and buttons, but **no function is lost**. Anything that leaves the panel
  stays reachable (right-click on the version row, a dropdown, or a pop-up).
- If the UI needs a long label or tooltip to explain a control, the design is wrong.
- The thumbnail and its hover tools (Re-take / Region / File, drag-drop, right-click)
  stay exactly as they are, for both kinds of version.
- A work version and a publish version get different layouts.

## Work version

From top to bottom:

1. **Thumbnail**, unchanged, plus a round **play button** in its bottom-left corner when
   the version has a preview (today's "Play preview" button). Several previews: the
   button opens the same menu `_play_row` builds today. No preview: no button.
2. **Title block**: work name (muted), version number with its badges, an `i` icon
   button (today's "Info" button, same `info_requested`), the author line.
3. **One primary button, "Open in Maya ▾"** (orange, the Works colour). The label
   follows today's rule (`Open in <DCC>`, or `Open`). The ▾ half opens a menu:
   Open folder, Copy path, then a separator and Publish Snapshot... These are the same
   actions as today's Open folder, Copy path and Publish Snapshot buttons.
4. **Notices, as rows**, directly under the button, never as a footer. Each row
   appears only when it has something to say:
   - *Who has it open*: one row per person, avatar initials, "Deniz has this open in
     Maya", and the time on the right. Replaces the "Who has this open" section; no
     "Nobody right now".
   - *Quick-check issues*: an amber panel headed "2 issues" with a chevron. Open, it
     lists each issue with Fix / Select as today (`check_requested`). Collapsed or
     open, the state is remembered per session.
   - *Local work state*: today's `local_state` card (Send to Studio, Ask to Send...,
     etc., from `local_work.py`) becomes one of these rows, same buttons.
   - *Missing scene file*: one red row, "Scene file is missing".
5. **Notes** as plain text, with a small pencil button that opens today's notes editor
   (`edit_notes_requested`). No "Notes" header, no "No notes." text: empty notes show
   nothing but the pencil.
6. **Uses N publishes**: a quiet link line that opens the Dependencies dialog
   (`dependencies_requested`). Hidden when nothing was recorded.

Removed from the panel, still reachable:

| Today | Where it goes |
|---|---|
| Import (unprotected) / Reference (unprotected) | Right-click on the version row, under a "For testing" submenu. No warning label. |
| Scene file path + Copy path | Open ▾ menu (Copy path); the path shows in the Info dialog and the Copy path tooltip. |
| Open folder, Publish Snapshot... | Open ▾ menu (both are also on right-click already). |
| Delivered by / Ingested from / Continued from lines | Info dialog (`info_dialog.py`). |
| Quick checks explanation line ("Advisory: ...") | Dropped; the Fix / Select buttons' disabled tooltip still says to open the version first. |

## Publish version

From top to bottom:

1. **Thumbnail**, unchanged, plus the same play button as the work side for the
   publish's preview (`preview_targets`).
2. **Title block** as on the work side; the author line ends with "from work vNNN"
   (today's "Published from" section).
3. **Two buttons**:
   - **Promote** (star icon, the theme's `promoted` colour). When this version is
     already promoted it becomes a quiet "Promoted" mark. Disabled with the reason
     when the user lacks the `promote` capability (access gate, as on right-click).
     Clicking it asks first (Arda, 2026-10-22): a short confirm naming the version and
     how many works follow PROMOTED (from the same "used by" data), with Promote /
     Cancel. Right-click Promote uses the same confirm. TM4's Promote did not ask; it
     is one click away on every publish now, and it reaches other people's scenes.
   - **Open ▾**: Open Read-only, Create Work From... (today's "Open Read-only" and
     "Work from This Publish..."). Shown only when today's conditions for those
     buttons hold; otherwise hidden.
4. **Notes**, as on the work side.
5. **Element cards**, one per element, the main body of the panel:
   - Header: role chip, file name, and a small `i` button. The `i` pops up the
     element's size, "Made by ..." / "Preview by ..." line, frame range, full path,
     "Missing on disk" when so, and View, Copy path, Open folder buttons.
   - Ingest row: "Ingest with" dropdown, the Follow dropdown (only when the publish
     has `follows`; today's options and default), then **Reference** (cyan, primary)
     and Import. Same behaviour, enable rules and `ingest_requested` as
     `_ingest_row` today, including "Choose from its N pieces..." for bundles.
   - An element no ingestor takes shows the header only. A preview element keeps its
     card like any other (some ingestors take previews); the thumbnail play button is
     an extra way to watch it, not a replacement.
   - Without a DCC attached (standalone hub) the cards show the header only.
6. **Validations**, a collapsible section. Collapsed it reads "6 passed · 1 ignored"
   (green / amber / red counts). Open, one row per check: a state icon, the check's
   label, and "after Fix" / "ignored: reason" on the right; the message is the
   tooltip, as today. "No validators ran" collapses to the header only, greyed.
7. **Dependencies**, a collapsible section. Collapsed it reads "uses 2 · used by 3".
   Open, it lists *Uses* (today's Inputs, including the amber "not in scene" state)
   and *Used by*, then a "Full tree..." link that opens the Dependencies dialog.
   *Used by* uses the Dependencies dialog's own definition (`engine/dependencies.py`
   `down()`: one row per consuming work, its newest consumer, filtered by
   `readable()`), so the count matches the dialog it links to. Not the raw
   `consumers_of`, which lists every version and skips the permission filter.
   (Builder's call, settled in review.)

Both sections start collapsed. Validations opens by itself when a check failed or was
ignored. (Settled in review:) the open/closed state is one flag per section for the
whole hub session, not per version; it survives selection changes and background
refreshes. A version with a failed or ignored check opens Validations when it is
selected, even if the user had closed it; a refresh of the same version never reopens
what the user closed. The quick-check issues panel on the work side follows the same
rule (opens for a version with issues, user collapse holds while that version stays
selected).

**Local work state on a publish version**: a publish version can be stored locally
too (`storage`), so the publish side gets the same notice row as the work side, under
the Promote / Open buttons, with today's choices. `_local_card` must stop finding
buttons and labels by their text: the panel exposes the controls it disables
(Open ▾ entries, element Reference / Import) and the missing-file row directly.

Removed from the panel, still reachable:

| Today | Where it goes |
|---|---|
| Import / Reference buttons at the top | Per-element Reference / Import on the cards; right-click keeps the version-level Import / Reference. |
| Make vNNN live / Roll back to vNNN | Right-click only. Its label is always "Make vNNN live" (no separate "Roll back" wording). |
| Open folder | Right-click, and the element `i` pop-up. |
| Element View / Copy buttons and the "Made by" lines | Element `i` pop-up. |
| "Elements", "Published from", "Inputs" headers | Gone; see above. |

## Right-click menus

They already hold almost everything (`build_version_menu` in `actions.py`). Changes:

- Work version: move "Import (unprotected)..." and "Reference (unprotected)..." into a
  "For testing" submenu, labels "Import" and "Reference". The confirm dialog that
  `ingest_work_version` shows today stays.
- Publish version: "Work from Publish..." becomes "Create Work From..." to match the
  Open ▾ menu; `live_action_text` always returns "Make vNNN live".
- "Open folder" and the "Copy" submenu (`add_locate_items`) already sit on both menus;
  no change.

## Constraints

- PySide6 hub only; no engine change is needed (`consumers_of` exists).
- No per-row or paint-time disk access (NAS rule): the `i` pop-up reads what the
  version dict already carries; "used by" is fetched off the UI thread like other
  slow calls, and the count shows "used by …" until it arrives.
- Colours: orange for the work Open button, cyan for the publish Reference button,
  `promoted` for Promote, amber for issues, never the yellow `filtered` colour.
- Both themes (dark and light) use the existing palette in `theme.py`.
- Keep stable object names for every control (tests use `findChild`); rename only
  where a control changes kind, and update the hub tests that use them.

## Left to the builder

Widget structure, the exact icon set (the hub's `icons.py` first), spacing, how the
pop-up is implemented (a frameless `QFrame` or a `QMenu` with a widget action), and
how the collapsed state is stored.
