# Work on your own disk

On a slow network, or with heavy scenes, you can save to your own disk and send only what others
need. Tik Manager 4 called this *localization*, and so does the settings page.

```{tik-diagram} local-work
```

## Turn it on

**Settings > User > Localization**, tick **Work in a Local Cache Folder on this machine**, and
click **OK**.

```{image} /images/hub/settings-localization.webp
:alt: The Localization page of the settings
```

If it is greyed out, the project does not allow it, or requires it. The page says which.

## Day to day

You save exactly as before. The difference is a badge on each version:

| Badge | Meaning |
|---|---|
| **local (not sent)** | Only on your disk. Others see that it exists, but cannot open it. |
| **changed since sent** | Sent once, and you have saved over it since. |
| **at studio** | Everyone can open it. |
| **on another machine (not sent)** | Someone else's. **Ask to Send** tells them you need it. |

- **Send to Studio** copies a version to the project folder and checks that every byte arrived. **Send All to
  Studio** does it for everything.
- **Publishing sends for you.** A publish is written on your disk first and appears for others only
  when all of it has arrived.
- **Make Available Locally** copies a version from the studio to your disk before you travel.
- **Free Local Space** removes copies the studio already has. It shows you the list first. If you set a
  **Cache limit** in the settings, it keeps the ones you used last, up to that size. You can enter another size there.

:::{warning}
A version that was never sent exists only on your disk. If the disk dies, the version dies with it. Send at
the end of the day.
:::

## Details

- Version numbers still come from the studio, so two people never get the same one.
- `tik local status PROJECT` says what is in effect and why, and `tik local send PROJECT --all`
  sends from a terminal.
- What a project allows is a [setting](settings.md#localization-policy) that your lead or
  TD chooses.
