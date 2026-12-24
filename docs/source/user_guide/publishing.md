# Publish

Publishing hands your work to everyone else. In your DCC, choose **Tik Manager > Publish
Scene**.

```{tik-diagram} publish
```

## The Publish window

```{figure} /images/dcc/maya-publish.webp
:alt: The Publish window over Maya, with two failed checks

Two checks failed. **Select** shows where, and **Fix** repairs what it can.
```

### Validations

Each row is a check. The **State** column tells you how it went:

| State | Meaning |
|---|---|
| Passed | Nothing to do. |
| Warning | Worth a look. It does not stop the publish. |
| Failed | The publish waits until this is fixed or ignored. |
| Scene changed | You changed something since this check ran. Run it again. |
| Not in this DCC | The check exists for another application. |
| Skipped | This publish does not need the check. The row says why. Nothing to do. |

- **Select** picks the problem objects in your scene.
- **Fix** repairs it for you, where Tik Manager knows how.
- **Ignore** publishes anyway. It asks for a reason, and the reason stays on the publish for
  everyone to read. Some checks cannot be ignored.
- **Validate All** runs them again after you have changed something.

### Extracts

These are the files the publish writes. Untick one you do not want this time. Selecting an
extract shows its settings on the right, where you can change them for this one publish. A value that cannot
be used turns red and says why, and **Publish** waits until it is fixed.

An extract that says **Skipped** is not written this time, and its row says why: for example the task is
at a stage that does not need it, or the file it is made from is not written either. Its box cannot be ticked.

Which checks and extracts you see depends on the **category**. A model gets different ones from an
animation. Your lead or TD [decides that](../studio_guide/categories.md), and can make a step depend on
another step or on the task with an [advanced publish](../studio_guide/advanced_publishes.md).

### Notes

Write what others need to know: what changed, what is still missing. Then click **Publish**.

Tick **Send to Review** to send the publish version to your lead as soon as it is made. If the work
has review notes that nobody answered yet, they are listed here: tick the ones this publish
answers. See [Review](review.md).

## After it

```{figure} /images/dcc/maya-publish-done.webp
:alt: The Publish window after a successful publish

The same scene, fixed and published.
```

```{image} /images/hub/details-publish.webp
:alt: The details of a published version: live and promoted, with its four files
:width: 420px
```

- The new version is **live**. Whoever loads this publish from now on gets it.
- Its files are read-only. Nothing you do to your scene changes them.
- Scenes that use the version before it now say that they are behind.

Made a mistake? Fix it and publish again. If others must not use the new one in the meantime, a
supervisor can [roll back](live_and_promoted.md).

If your scene had unsaved changes, Tik Manager saved it over the open work version first, so the
publish and the work version always match.

## Publish without a DCC

- **Publish Snapshot...** in a version's right-click menu publishes the file as it is, without
  checks or extracts. It suits a PDF, a reference picture or a file from an application Tik Manager does not
  run in.
- On a render farm or in a script, `tik publish` runs the same checks and extracts with no
  window. See [the command line](../developers_guide/cli.md#tik-publish).
