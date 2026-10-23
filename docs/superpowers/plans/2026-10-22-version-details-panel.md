# Version Details Panel Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild the hub's right-hand version panel to the agreed TM5-181 design: fewer words and buttons, nothing lost.

**Architecture:** The small reusable pieces (notice row, collapsible section, play badge, element info pop-up, split button) go in a new `views/details_parts.py`. `DetailsPanel.show_work_version` and `show_publish_version` in `views/details_panel.py` are rewritten on top of them. The main window keeps doing every action through the existing signals; two new ones are added (`promote_requested`, `used_by` loading). Menus in `actions.py` get the small renames.

**Tech Stack:** Python 3.11+, PySide6, pytest-qt (offscreen).

**Spec:** `docs/design/version-details-panel.md` (mockups: Round 2 page of https://claude.ai/artifact/XHMjaA8n96XxfJ3bzsiH3P).

## Global Constraints

- PySide6 hub only. No engine change; `publish_versions.dependencies` (direction `down`) already gives "used by".
- No per-row or paint-time disk access. The `i` pop-up reads only the version dict. "Used by" is fetched with `self.background.run`, never on the UI thread.
- Colours: orange (`primary` role) for the work Open button, cyan for the publish Reference button, the theme's `promoted` colour for Promote, `warning` for issues. Never the `filtered` yellow.
- Both themes: use roles from `theme.py` only, no hard-coded colours. New roles go in both palettes.
- Keep object names stable for controls that keep their job: `ingest_with:<role>`, `follow:<role>`, `import:<role>`, `reference:<role>`, `pieces:<role>`, `check_fix:<plugin>`, `check_select:<plugin>`, `version_info`, `dependencies`, `local_state`, `local:<key>`.
- TM4 terms only: work version, publish version, publish, promote, live.
- Before each commit: `ruff check .`, `ruff format --check .`, `QT_QPA_PLATFORM=offscreen python -m pytest -q hub/pytests`.

## Review Focus

1. **No DCC attached (standalone hub).** The work Open button still opens in the work's DCC. The publish Open ▾ is hidden when neither Read-only nor Create Work From applies. Element cards show the header only. Test: `test_publish_cards_without_dcc_show_header_only`.
2. **A deleted version.** Every action control is disabled, as today. Test: `test_deleted_publish_version_disables_promote_open_and_ingest`.
3. **A long file name or path** never widens the panel past its minimum width of 280. Test: `test_long_element_name_does_not_widen_panel`.
4. **Selection changes while "used by" is loading.** A late answer for another version is dropped. Test: `test_late_used_by_for_other_version_is_ignored`.
5. **A version with no notes, no presence, no issues and no inputs** shows no empty headers or "No …" texts. Test: `test_clean_work_version_shows_no_empty_sections`.

---

### Task 1: Building blocks

**Files:**
- Create: `hub/tik_manager5_hub/views/details_parts.py`
- Modify: `hub/tik_manager5_hub/theme.py` (add roles `notice`, `notice-warning`, `notice-danger`, `element-card`, `fold`, `promote`)
- Test: `hub/pytests/test_details_parts.py`

**Interfaces:**
- Produces:
  - `class NoticeRow(QFrame)`: `__init__(self, text: str, tone: str = "info", lead: QWidget | None = None, trail: QWidget | None = None)`. `tone` is one of `"info" | "warning" | "danger"` and maps to roles `notice`, `notice-warning`, `notice-danger`. `self.text_label: QLabel`, `self.extra: QVBoxLayout` (for buttons or child rows).
  - `class FoldSection(QWidget)`: `__init__(self, key: str, title: str, summary: list[tuple[str, str]], opened: bool)`. `summary` holds `(text, role)` parts. `self.body: QVBoxLayout`, `is_open() -> bool`, `set_open(bool)`, `toggled = Signal(str, bool)` with the key. The header is a flat `QPushButton` named `fold:<key>` with a chevron.
  - `FOLDS: dict[str, bool]`: the module-level session memory, read and written by the panel.
  - `def play_badge(parent: QWidget) -> QPushButton`: a round 36 px button with a play icon, object name `play_preview`, positioned by its caller bottom-left on the thumbnail.
  - `class ElementInfo(QFrame)`: a `Qt.Popup` frame. `__init__(self, element: dict, parent: QWidget)`. It shows the role, name, size (`human_size`), the `element_text` and `sequence_text` lines, the path (role `mono`, breakable), "Missing on disk." when `exists is False`, and View, Copy path, Open folder buttons. Signals: `view = Signal(str)`, `reveal = Signal(str)`.
  - `def split_button(text: str, role: str, actions: list[tuple[str, Callable[[], None], bool]]) -> tuple[QPushButton, QToolButton]`: a main button plus a ▾ `QToolButton` whose `QMenu` holds `(text, slot, enabled)` entries, laid out flush.

- [ ] **Step 1: Write the failing tests**

```python
def test_fold_section_remembers_state_by_key(qtbot):
    from tik_manager5_hub.views import details_parts as p

    p.FOLDS.clear()
    s = p.FoldSection("validations", "Validations", [("6 passed", "live")], opened=False)
    qtbot.addWidget(s)
    assert not s.is_open() and s.body.parentWidget().isHidden()
    s.findChild(QPushButton, "fold:validations").click()
    assert s.is_open() and p.FOLDS["validations"] is True


def test_notice_row_tone_sets_role(qtbot):
    row = NoticeRow("2 issues", tone="warning")
    assert row.property("role") == "notice-warning"


def test_element_info_shows_missing_and_emits_view(qtbot):
    info = ElementInfo(
        {
            "role": "cache",
            "path": "hero.abc",
            "abs_path": "/p/hero.abc",
            "size": 14000,
            "exists": False,
        },
        None,
    )
    texts = [l.text() for l in info.findChildren(QLabel)]
    assert "Missing on disk." in texts
    assert not info.findChild(QPushButton, "element_view").isEnabled()


def test_split_button_menu_lists_actions(qtbot):
    main, more = split_button(
        "Open in Maya",
        "primary",
        [("Open folder", lambda: None, True), ("Copy path", lambda: None, False)],
    )
    assert [a.text() for a in more.menu().actions() if a.text()] == ["Open folder", "Copy path"]
    assert not more.menu().actions()[1].isEnabled()
```

- [ ] **Step 2: Run them; they fail on import.** Run: `QT_QPA_PLATFORM=offscreen python -m pytest -q hub/pytests/test_details_parts.py`
- [ ] **Step 3: Implement `details_parts.py` and the theme roles** as specified in Interfaces. Use `icons.py` for the chevron, play, info and pencil icons where they exist; otherwise draw small stroke icons there in the same style.
- [ ] **Step 4: Run the tests; they pass.**
- [ ] **Step 5: Commit** `feat(hub): details panel building blocks (TM5-181)`

### Task 2: Work version layout

**Files:**
- Modify: `hub/tik_manager5_hub/views/details_panel.py` (`show_work_version`, `_quick_checks`, `_title`, new `_notes`, `_notices_box`)
- Test: `hub/pytests/test_hub_window.py`, `test_hub_quick_checks.py`, `test_hub_dcc.py`, `test_hub_thumbnails.py`, `test_hub_locate.py` (update the assertions that read removed texts)

**Interfaces:**
- Consumes: Task 1 parts.
- Produces:
  - `DetailsPanel.notices: QVBoxLayout`: the notices box, directly under the primary button on both kinds of version.
  - `DetailsPanel.disable_unreachable(why: str) -> None`: disables Open, Import, Reference, Publish Snapshot, Read-only and Create Work From (menu actions included) and the element ingest buttons, with `why` as tooltip. It replaces the missing-file row's text with "Not on this machine: see above." (Task 4 uses it.)
  - Object names: `open_version` (main Open button), `open_more` (▾), `edit_notes`, `notice:presence`, `notice:issues`, `notice:missing`, `uses_link`.

- [ ] **Step 1: Write the failing tests**

```python
def test_work_version_has_one_open_button_with_menu(window_with_work):
    d = window_with_work.details
    assert d.findChild(QPushButton, "open_version").text() == "Open in Maya"
    menu = d.findChild(QToolButton, "open_more").menu()
    assert [a.text() for a in menu.actions() if a.text()] == [
        "Open folder",
        "Copy path",
        "Publish Snapshot...",
    ]
    assert d.findChild(QPushButton, "work_version_import") is None  # right-click only now


def test_clean_work_version_shows_no_empty_sections(window_with_work):
    texts = [l.text() for l in window_with_work.details.findChildren(QLabel)]
    for gone in (
        "NOTES",
        "No notes.",
        "WHO HAS THIS OPEN",
        "Nobody right now",
        "SCENE FILE",
        "INPUTS",
        "Nothing recorded.",
    ):
        assert gone not in texts


def test_presence_and_issues_show_as_notice_rows(quick_window):
    # after a save with 1 issue (see the quick checks test)
    row = window.details.findChild(QFrame, "notice:issues")
    assert row.property("role") == "notice-warning" and "1 issue" in row.text_label.text()
    assert window.details.findChild(QPushButton, "check_fix:quick_ngons") is not None
```

- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Rewrite `show_work_version`**: thumbnail plus `play_badge` (when `preview_media`; several previews give the same menu `_play_row` builds), then the title with `version_info` as an icon button, then the meta line, then `split_button` (`Open in <DCC>`; menu: Open folder → `reveal_requested(scene)`, Copy path → clipboard, separator, Publish Snapshot... → `snapshot_requested`), then the notices box, then the notes (plain label plus a pencil `edit_notes` button; empty notes show the pencil only), then `uses_link` ("Uses N publishes", hidden when `inputs` is empty, emits `dependencies_requested`).
  - Notices: one `notice:presence` row per person (initials avatar as `lead`; text "<name> has this open in <DCC>"; the `since` time as `trail`; host in the tooltip). One `notice:issues` row with a `FoldSection`-style chevron under key `issues`, holding today's per-issue Fix and Select rows. One `notice:missing` danger row, "Scene file is missing", when `scene_exists` is false.
  - Delivered / ingested / origin lines go: `info_dialog.py` already shows them, so check it does and drop them here.
- [ ] **Step 4: Update the old assertions** in the listed test files to the new names and texts; run the whole hub suite; it passes.
- [ ] **Step 5: Commit** `feat(hub): calmer work version details (TM5-181)`

### Task 3: Publish version layout, element cards and validations

**Files:**
- Modify: `hub/tik_manager5_hub/views/details_panel.py` (`show_publish_version`, `_ingest_row`, new `_element_card`, `_validations`)
- Test: `hub/pytests/test_hub_dcc.py`, `test_hub_window.py`, new tests in `hub/pytests/test_details_publish.py`

**Interfaces:**
- Consumes: Task 1 parts, Task 2 `notices` / `_notes` / `_title`.
- Produces:
  - `promote_requested = Signal(object)` on `DetailsPanel`.
  - Object names: `promote`, `promoted_mark`, `open_publish` (the Open ▾ `QToolButton`), `element_info:<role>`, `fold:validations`, `fold:dependencies`.

- [ ] **Step 1: Write the failing tests**

```python
def test_publish_version_promote_and_open_menu(dcc_window_with_publish):
    d = window.details
    assert d.findChild(QPushButton, "promote").text() == "Promote"
    menu = d.findChild(QToolButton, "open_publish").menu()
    assert [a.text() for a in menu.actions()] == ["Open Read-only", "Create Work From..."]
    assert d.findChild(QPushButton, "work_from_publish") is None

def test_element_card_keeps_ingest_controls_and_info(dcc_window_with_publish):
    d = window.details
    for name in ("ingest_with:cache", "reference:cache", "import:cache"):
        assert d.findChild(QWidget, name) is not None
    d.findChild(QPushButton, "element_info:cache").click()
    assert d.findChild(ElementInfo) is not None

def test_validations_fold_summary_and_auto_open(window_with_ignored_check):
    fold = d.findChild(FoldSection, "validations")
    assert fold.is_open()  # an ignored check opens it
    assert "1 ignored" in fold.summary_text()

def test_publish_cards_without_dcc_show_header_only(window_with_publish):
    assert d.findChild(QComboBox, "ingest_with:cache") is None
    assert d.findChild(QPushButton, "element_info:cache") is not None

def test_deleted_publish_version_disables_promote_open_and_ingest(...): ...
def test_long_element_name_does_not_widen_panel(...): assert window.details.width() <= ...
```

- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Rewrite `show_publish_version`**:
  - The thumbnail with `play_badge` from `preview_targets`, then the title (the meta line ends " · from work vNNN" when `source_text` is known), then a row with Promote and Open ▾, then the notices box, then the notes, then one card per element, then the Validations fold, then the Dependencies fold (Task 4 fills it).
  - **Promote:** role `promote`. When `version["is_promoted"]`, show a `promoted_mark` label "Promoted" (role `tone-promoted`) instead. Disabled when deleted. The access gate's disabling also applies: call the same `gate_menu`-style check through the main window, which already gates right-click; add a `"promote"` button key to `access_gate.action_for`.
  - **Open ▾:** show it only when `self.dcc` is attached, the work's DCC matches, and `has_scene_for(version, self.dcc)` holds (today's rule).
  - **Element card** (role `element-card`): a header with the role chip, the name (elided, tooltip = full name) and `element_info:<role>`, which opens `ElementInfo` under it; its `view` emits `view_requested` and its `reveal` emits `reveal_requested(folder)`. Under the header, today's `_ingest_row` content: the Ingest with and Follow combos on one line when the width allows, then Reference (role `primary-publish`) and Import. Keep today's enable rules, `preferred` and the pieces button.
  - **Validations:** a `FoldSection("validations", ...)`. The summary counts `passed` (+ fixed) in `live`, ignored and warning in `warning`, failed in `danger`. Rows are `_validation_row` with a state icon. It is open when any check failed, warned or was ignored and the user has not closed it for this same version id; otherwise `FOLDS.get("validations", False)`. No checks: the header only, muted, "No validators ran".
  - Track `self._shown_id` so that a refresh of the same version keeps the user's choice.
- [ ] **Step 4: Update the old assertions** (`work_from_publish`, `open_read_only`, `play_preview`, `copy_element_path`, "Make vNNN live") in the listed tests; run the whole hub suite; it passes.
- [ ] **Step 5: Commit** `feat(hub): publish version cards, Promote and validations fold (TM5-181)`

### Task 4: Dependencies fold, local work notice and Promote confirm

**Files:**
- Modify: `hub/tik_manager5_hub/views/details_panel.py` (`_dependencies`, `set_used_by`)
- Modify: `hub/tik_manager5_hub/main_window.py` (`on_version_selected`: fetch used-by; wire `promote_requested`)
- Modify: `hub/tik_manager5_hub/local_work.py` (`_local_card` goes into `details.notices`; use `disable_unreachable`)
- Modify: `hub/tik_manager5_hub/actions.py` (`promote` asks first)
- Test: `hub/pytests/test_details_publish.py`, `test_hub_local_work.py`

**Interfaces:**
- Consumes: `DetailsPanel.notices`, `disable_unreachable` (Task 2), `promote_requested` (Task 3).
- Produces: `DetailsPanel.set_used_by(version_id: str, result: dict | None) -> None`, where `result` is the `publish_versions.dependencies` answer (`root.children`, `hidden`).

- [ ] **Step 1: Write the failing tests**

```python
def test_dependencies_fold_lists_uses_and_used_by(window_with_consumer):
    fold = d.findChild(FoldSection, "dependencies")
    assert fold.summary_text() == "uses 1 · used by 1"
    fold.set_open(True)
    assert "Used by" in texts and "SH0010 anim v001" in texts

def test_late_used_by_for_other_version_is_ignored(qtbot, window):
    window.details.set_used_by("pv-other", {"root": {"children": [{}, {}]}})
    assert "used by …" in fold.summary_text()

def test_promote_asks_first(dialogs, window_with_publish):
    dialogs.answers = [False]
    d.findChild(QPushButton, "promote").click()
    assert not version_is_promoted()
    dialogs.answers = [True]
    d.findChild(QPushButton, "promote").click()
    assert version_is_promoted()

def test_local_publish_version_gets_notice_row(...):
    assert window.details.notices.indexOf(window.details.findChild(QFrame, "local_state")) >= 0
```

- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement.**
  - **`_dependencies(version)`:** a `FoldSection("dependencies", ...)`. "Uses" comes from `version["inputs"]` (today's `_inputs` texts, with "not in scene" in `warning`). "Used by" shows "used by …" until `set_used_by` arrives. Rows read "<work_name> v<uses_number>". A "Full tree..." link (object name `dependencies`) emits `dependencies_requested`.
  - **Main window:** for a publish version, `background.run(lambda: api.call("publish_versions.dependencies", record_id=id, direction="down", depth=1), lambda r: self.details.set_used_by(id, r), lambda _e: self.details.set_used_by(id, None))`. On the work side, Uses only; no fetch.
  - **`set_used_by`:** ignore a result whose id is not the shown version's. `None` shows "used by ?" with the error as tooltip.
  - **Local work:** `_local_card` adds its frame to `details.notices` (role kept), and calls `details.disable_unreachable(why)` instead of matching button and label texts.
  - **`actions.promote(version)`:** `confirm(self, "Promote", f"Promote {number_text}?", detail, action="Promote")`. `detail` is "Works that follow PROMOTED will switch to it." plus " N works use this publish." when the used-by count is known (`self.details.used_by_count`). The right-click Promote goes through the same method.
- [ ] **Step 4: Run the whole hub suite; it passes.**
- [ ] **Step 5: Commit** `feat(hub): dependencies fold, local notice row, confirm Promote (TM5-181)`

### Task 5: Right-click menus and wording

**Files:**
- Modify: `hub/tik_manager5_hub/actions.py` (`build_version_menu`)
- Modify: `hub/tik_manager5_hub/views/access_gate.py` (`live_action_text`, `live_action_text_matches`)
- Test: `hub/pytests/test_hub_dcc.py`, `test_hub_units.py`

- [ ] **Step 1: Write the failing tests**

```python
def test_live_action_text_never_says_roll_back():
    assert (
        live_action_text({"number": 1, "number_text": "v001", "live_number": 3}) == "Make v001 live"
    )


def test_work_version_menu_puts_import_reference_under_for_testing(dcc_window_with_work):
    menu = window.build_version_menu(version)
    sub = next(a.menu() for a in menu.actions() if a.text() == "For testing")
    assert [a.text() for a in sub.actions()] == ["Import...", "Reference..."]


def test_publish_menu_says_create_work_from(dcc_window_with_publish):
    assert "Create Work From..." in [a.text() for a in window.build_version_menu(pv).actions()]
```

- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement.**
  - `live_action_text` always returns `f"Make {text} live"`, and the regex in `live_action_text_matches` drops "Roll back".
  - The work version's Import / Reference go into a `QMenu("For testing")`, still calling `ingest_work_version` (its confirm stays).
  - "Work from Publish..." is renamed "Create Work From...". Add it to `access_gate.MENU_ACTIONS` if the old text was listed there.
- [ ] **Step 4: Run the whole hub suite, `ruff check .` and `ruff format --check .`; all pass.**
- [ ] **Step 5: Commit** `feat(hub): right-click menu wording for the new panel (TM5-181)`

### Task 6: Look check

- [ ] **Step 1:** Render the panel offscreen for: a work version (clean), a work version with presence and issues, a publish version with sections closed, and a publish version with sections open and the `i` pop-up showing. Do this in the dark and light themes, at the window size of 1440×880. Save to `/mnt/project-files/hub-screenshots/details-panel/`.
- [ ] **Step 2:** Compare against the Round 2 mockups. Fix spacing or role differences, rerun the suite, and commit `fix(hub): details panel polish (TM5-181)`.
- [ ] **Step 3:** Remote Control check in real Maya on Arda's PC (`D:\dev\tik-manager5`): the panel inside a Maya-attached hub, ingest from a card, and Promote with its confirm. Use real captures.
