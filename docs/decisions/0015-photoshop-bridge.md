# 0015: Photoshop through a UXP panel and a host outside it

Status: superseded by 0020 on 2026-12-31: Tik Manager 5 no longer supports Photoshop. Was
accepted on 2026-10-15 (TM5-96). The code is in the history before that change.

## Context

Every other DCC Tik Manager supports runs Python, so the bridge runs inside it. Photoshop
has no Python. Tik Manager 4 reached it three ways at once: a CEP panel, copied into
Adobe's extensions folder and edited by hand (two absolute paths, in two files), unlocked
by a `PlayerDebugMode` registry file; frozen executables the panel's buttons ran; and COM
(`win32com`), through which those executables drove the active document. That made
Photoshop Windows-only, CEP is deprecated, and anything on the computer could drive
Photoshop through COM.

Affinity and other apps with no Python come next, so the answer has to be reusable.

## Decision

**A UXP panel inside Photoshop, a Python host outside it, a WebSocket between them.**

- **The panel** (`bridge/tik_bridge/photoshop_setup/uxp`, manifest v5) holds no pipeline
  logic. It answers a dozen generic scene calls (`info`, `save`, `open`, `thumbnail`,
  `place`, `layers`, `select`, `delete`, `relink`, `xmp_get`, `xmp_set`) with
  Photoshop's DOM and `batchPlay`. Its buttons send the artist's clicks with the notes
  typed in it; Photoshop's document events go to the host, which refreshes an attached
  hub.
- **The host** (`tik_bridge.photoshop_setup.host`) runs in Tik Manager's own Python. It
  is the same hub attachment every DCC has (`HubAttach` with a `PhotoshopHandler`): the
  hub attaches to it, and New Version and Publish Scene run through `Session` exactly as
  they do in Maya. The handler decides what to save and with which `batchPlay`
  descriptor, so all of that is tested in Python.
- **The link** (`tik_bridge.photoshop_link`): UXP plugins can open a WebSocket but cannot
  listen for one, so the host is the server. It listens on 127.0.0.1 on a free port and
  writes the port and a fresh random token to an owner-only link file in the runtime
  folder, as the sidecar's discovery file does. Only a client that can read that file
  connects. The server is ~300 lines of standard library (RFC 6455: text frames,
  fragments, ping, close).
- **Starting the host:** the panel's first click starts it through a launcher written at
  install time (a `.vbs` on Windows so no console flashes, a tiny `.app` on macOS),
  using UXP's `launchProcess` permission. Photoshop asks the artist once. A second host
  sees the first one's link file answering and exits. The host stops by itself once no
  panel has been connected and no hub has been open for ten minutes.
- **Stamps in XMP:** an ingested file is placed as a smart object, linked (Reference) or
  embedded (Import). Its input stamp goes in the document's own XMP (`tik:inputs`, JSON
  keyed by layer id), so it travels with the `.psd` and survives renaming layers. A
  linked smart object is relinked in place on update.
- **Install:** `tik dcc install photoshop` writes the panel, a `.ccx` of it and the
  launcher into `%LOCALAPPDATA%\Tik\photoshop` (macOS `~/Library/Application
  Support/Tik/photoshop`), then installs the `.ccx` with Adobe's Unified Plugin Installer
  Agent when Creative Cloud has it. Otherwise the artist double-clicks the `.ccx`. One
  panel serves every Photoshop version.
- **Floor:** Photoshop 2023 (24.4) or newer, on Windows and macOS. That is about four
  years of releases, matching the back-compatibility goal for primary DCCs.

## Consequences

- Better than TM4: macOS works, nothing goes in the registry, nothing is edited by hand,
  only the token holder can drive Photoshop, images can be ingested (TM4 could only open
  a `.psd`), and ingested images are tracked and updated like any DCC's inputs.
- The pattern carries over to the next app with no Python: a panel in the app's own
  extension system, answering generic calls; a handler in the host; the same link.
- The panel's JavaScript is tested in Node against a pretend Photoshop, over the real
  link (`tests/bridge/uxp_harness.js`). Nothing in it has run in a real Photoshop yet.
  The `batchPlay` descriptors (`save` formats, `placeEvent`, `placedLayerRelinkToFile`,
  the XMP `get`/`set`) come from Adobe's documentation and community recipes, and need a
  check in Photoshop 2023 and 2026. So do two other points:
  - Whether the manifest's `ws://127.0.0.1` domain admits any port. Some reports say only
    `"all"` works.
  - Whether Adobe's installer accepts an unsigned `.ccx`.
- Not done yet: the Krita half of the "2D apps" parity row (Krita runs Python, so it
  takes the ordinary in-DCC bridge), and a signed `.ccx` for studios that block unsigned
  plugins.
