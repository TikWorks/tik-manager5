# Review

To show your work to your lead, send it for review. In your DCC, choose **Tik Manager > Send to
Review**. Your lead looks at it in the hub, writes notes on the frames, and chooses **Approve** or
**Retake**. The notes come back to you on the version.

```{tik-diagram} review
```

Nothing here needs a production tracker or another program. A review never stops you: you can keep
saving and publishing while a version waits.

## Send a version

```{image} /images/hub/review-send.webp
:alt: The Send to Review dialog with the version's picture, a note and the For list
:width: 460px
```

Write one line about what to look at, and click **Send**. The task moves to **Review**.

There are four places to send from. They all do the same thing:

| Where | What is sent |
|---|---|
| **Tik Manager > Send to Review** in your DCC | The work version your scene is at, as it was last saved. |
| Right-click a version in the hub, or the **▾** beside its main button | That work version or publish version. |
| **Send to Review** ticked in **Create Preview** | The open work version, with the preview just made. Its label is the note. |
| **Send to Review** ticked in **Publish Scene** | The publish version it makes, with the publish notes. |

- **What reviewers see** is the version's newest preview. With several previews, the dialog lets you
  choose. Without one they see the version's picture, and from a DCC the dialog offers **Create
  Preview** first.
- **For** is everyone who may review this task, unless you pick names. Named people find it on top of
  their list.
- **Unsaved changes?** The dialog says so and offers **New Version** first. Send to Review itself
  never saves your scene.
- **Changed your mind?** The same menu has **Withdraw from Review** while the version waits.

A publish version without a preview of its own is shown with the preview of the work version it was
made from.

## Review what was sent

If you may review somewhere in the project, the tree has a third list: **To review**. The number
beside it is how many versions wait for you.

```{figure} /images/hub/to-review.webp
:alt: The hub on To review: three versions wait, grouped under Today and Yesterday

Each row is a version: its picture, its name, who sent it and their note.
```

Select a row to see the version as anywhere else in the hub. To open the review window, double-click
the row, press `Enter`, or click **Review** in the details. Right-click a day and choose **Review
all** to start at that day's first version.

Your own versions are not in the list, and you cannot approve them. A one-person project can
[allow it](settings.md#review).

### The review window

```{figure} /images/hub/review-window.webp
:alt: The review window: the queue on the left, a frame with a circle and an arrow drawn on it, the note box and the Retake and Approve buttons on the right

A circle and an arrow on frame 1031, and the note that goes with them.
```

1. **Find the frame.** `←` and `→` step one frame, `Space` plays, `Home` and `End` jump. The number
   under the picture is the frame number of the artist's scene.
2. **Draw on it**, if a picture says it better: pen, arrow, box, circle and text, in five colours.
   **Undo** or `Ctrl+Z` takes the last stroke back.
3. **Write the note** and click **Add note**, or press `Ctrl+Enter`. The note keeps its frame and
   its drawing. `↑` and `↓` move between the notes.
4. **Decide.** **Approve** needs nothing more. **Retake** needs at least one note, or a line in the
   box above the buttons. The window then moves to the next version that waits. `N` and `P` move
   through the list without deciding.

A decision can be changed: decide again. The earlier one stays in the history.

**Approve does not finish the task**, because a task often holds several works. Tick **Task done**
beside the button when it does. **Retake** moves the task to **Retake**.

:::{note}
The frames are read with ffmpeg, the same program that [makes the movies](saving.md#movies). Without it
the window shows the version's picture and says *ffmpeg was not found*. Notes and decisions work all
the same.
:::

## Read your notes

A version shows how its review went in the versions list: **In review**, **Approved**, or the number
of notes that came back. A task that needs another pass is on top of **My tasks**, under **Retake**.

```{image} /images/hub/review-notes.webp
:alt: The details of a version: Jane Doe asked for a retake, with two notes, each with its frame number and a tick box
:width: 410px
```

Select the version. The **Review** block in the details has the decision and every note with its
frame.

- **Click a note** to open the review window on that frame, with the drawing.
- **Reply** under a note when you have a question.
- **Tick a note** when you have dealt with it.

When you save the next version with **New Version**, or publish, the dialog lists the notes that are
still open. Tick the ones this version answers. Then send it again: your lead sees what is left.

## Who may do what

| | You need |
|---|---|
| Send your own version, withdraw it, reply, tick the notes on your work | To be able to save versions there. |
| Write notes, draw, Approve, Retake, send someone else's version | The **review** right. Leads and supervisors have it. |

In a project without a studio, or in a studio whose access mode is
[Open](../studio_guide/people_and_roles.md#how-strict-it-is), everyone may review.

## Good to know

- **Long movies.** Stepping through a shot is immediate. In a movie of several thousand frames, a jump
  far in takes a second or two, and playing there is slower than real time. Measured on 3,600 frames at
  1280 x 720: 1.7 seconds to jump to the middle, and about 16 of 24 frames per second near the end.
- **Sound** and comparing two versions are not there yet.
- **Trackers.** Reviews stay in Tik Manager for now. In a project that follows Kitsu, ftrack or Flow,
  the task's status is left to the tracker.
- **From a terminal:** `tik review list`, `show`, `send`, `approve` and `retake` do the same. See the
  [command line](../developers_guide/cli.md).
