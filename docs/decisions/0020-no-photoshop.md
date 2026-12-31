# 0020: Tik Manager 5 does not support Photoshop

Status: accepted on 2026-12-31. Supersedes 0015.

## Context

Tik Manager 4 supported Photoshop. Tik Manager 5 had a new integration for it (0015): a UXP
panel, a host process outside Photoshop and a WebSocket between them. It was tested only
against a simulated Photoshop and never ran in the real application.

Adobe did not give the project a developer license, so nobody working on Tik Manager can test
it. It was also the most expensive integration to keep: Photoshop runs no Python, so nothing
the other DCCs share covered the panel, the link or Adobe's plugin installer.

## Decision

Arda decided on 2026-12-31 to drop Photoshop and keep Substance 3D Painter, which runs Python
like the other DCCs.

- The panel, host, link, handler, plugins, detection and installer steps are removed.
- This is a deliberate exception to the rule that no TM4 feature is dropped. It is the only one.

## Consequences

- Works imported from a TM4 project keep their Photoshop name and logo in the hub. Opening
  one from the hub uses the viewer set for its file type, or else the program the system
  opens it with. New Version and Publish Scene from inside Photoshop are gone.
- A new `.psd` or `.psb` comes in with **New Work from File**, as a standalone work.
- Krita still writes a layered `.psd` and brings one in.
- An alpha install that added the panel leaves it behind. Remove it in Creative Cloud (Stock &
  Marketplace > Plugins) and delete Tik Manager's Photoshop folder
  (`%LOCALAPPDATA%\Tik\photoshop`, or `~/Library/Application Support/Tik/photoshop`).
- The WebSocket pattern in 0015 stays a reference for another application without Python.
