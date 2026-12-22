# Production trackers

Tik Manager can follow a project in **Kitsu**, **ftrack** or **Flow Production Tracking** (once
ShotGrid). It takes the assets, shots, tasks, people and statuses from there, and reports publishes
back.

There is nothing to install.

## Link a project

1. Choose **Project > Production Tracker...**
2. Pick the tracker, type its address and your login, and click **Connect**.
3. Pick the project it should follow and click **OK**.
4. Choose **Project > Sync with ...** to bring its structure in. You see what it would change
   first.

```{image} /images/hub/settings-tracker.webp
:alt: The Production Tracker page of the settings
```

What to type:

| Tracker | Address | Login | Secret |
|---|---|---|---|
| Kitsu | `https://kitsu.mystudio.com` | your email | your password |
| ftrack | `https://mystudio.ftrackapp.com` | your user name | your API key (*My Account > Security settings*) |
| Flow | `https://mystudio.shotgrid.autodesk.com` | a script name | that script's key (*Admin > Scripts*) |

If your Flow site signs you in through a browser, click **Sign in with browser** instead. You need no
key.

:::{admonition} ftrack and Flow are new
:class: warning
They have been tested against stand-in servers only so far. Try them on a test project first.
:::

You can also begin at the other end: **New Project > From Production Tracker...** makes a
project from one that is already in the tracker.

## Who owns what

When the tracker owns the structure, the hub does not let you change it, because the next sync would undo
that. Assignments and statuses are read-only too, and say *Managed by Kitsu*.

## Your password

Tik Manager does not keep it. It keeps the session the tracker gives you, for you only, in your
computer's own secret store (Windows, the macOS Keychain, or your Linux desktop's keyring).
**Sign out** forgets it.

:::{dropdown} Farms, launchers and scripts
Set environment variables instead of signing in:

- Kitsu: `TIK_KITSU_LOGIN` and `TIK_KITSU_PASSWORD`, or `TIK_KITSU_TOKEN`
- ftrack: `TIK_FTRACK_API_USER` and `TIK_FTRACK_API_KEY`
- Flow: `TIK_FLOW_SCRIPT_NAME` and `TIK_FLOW_SCRIPT_KEY`

From a terminal:

    tik tracker login --tracker ftrack --url https://mystudio.ftrackapp.com --login jane
    tik tracker link /projects/The_Lighthouse --tracker ftrack --url https://mystudio.ftrackapp.com --project "The Lighthouse"
    tik tracker sync /projects/The_Lighthouse --dry-run

On a computer with no secret store, such as a Linux box without a desktop, the session is kept in
`trackers.json` in your settings folder, readable by you only.
:::
