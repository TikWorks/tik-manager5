# Live and promoted

Every publish has two markers on it.

```{tik-diagram} pointers
```

- **Live** is the version people get when they do not ask for a particular one. Every publish
  moves it forward by itself.
- **Promoted** is the version you have approved. It moves only when you say so. Use it for what the client
  has signed off, or for what the next department should build on.

A version never changes once it is published. Only the markers move.

```{image} /images/hub/publish-menu.webp
:alt: The right-click menu of a publish version, with Make live and Promote at the top
:width: 340px
```

## Roll back a bad publish

1. Select an older version on the **Publish** tab.
2. Click **Roll back to v002**.

Everyone who follows live gets version 2 from then on. Version 3 is still there, and publishing again
makes version 4.

## Promote a version

Select it and click **Promote**. Tik Manager notes who did it, and why.

Both take the **Supervisor** role or higher.

## For programs that only know file paths

Next to the version folders, Tik Manager keeps a folder called `LIVE` and one called `PROMOTED`. Their paths
never change, and their content is always the right version:

```
publish/model_Model_main/
├── v001/
├── v002/
├── v003/
├── LIVE/        the files of v003
└── PROMOTED/    the files of v002
```

A scene can read them on purpose too: choose **Follow LIVE** or **Follow PROMOTED** when you bring a
publish in.

A project that does not need these folders can turn them off in
[Settings > Project > Publishing](../studio/settings.md#publishing).
