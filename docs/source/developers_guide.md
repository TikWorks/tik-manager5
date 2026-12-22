# Developers Guide

No two pipelines are the same. You can add checks, extracts and ingests of your own, and drive Tik Manager from
your own tools.

Start with [your first check](developers_guide/first_plugin.md): a naming rule, from nothing to running in the Publish
window, in ten minutes.

```{toctree}
:maxdepth: 1
:caption: Extend

developers_guide/first_plugin
developers_guide/plugins
developers_guide/workflows
developers_guide/tm4_plugins
developers_guide/automation
```

```{toctree}
:maxdepth: 1
:caption: Reference

developers_guide/api
developers_guide/cli
developers_guide/sidecar_protocol
developers_guide/sidecar_methods
developers_guide/schema
```

```{toctree}
:maxdepth: 1
:caption: Contribute

developers_guide/contributing
```

## How it fits together

```{tik-diagram} architecture
```

| Part | Where | Runs in |
|---|---|---|
| Engine | `src/tik_manager5` | Any Python 3.9 or newer. Standard library only; it never imports Qt or a DCC. |
| Bridge | `bridge/tik_bridge` | Inside each DCC |
| Hub | `hub/` | PySide6, in its own process, with Python 3.11 or newer |
| Sidecar | `tik sidecar` | A helper process: the engine over JSON-RPC on `127.0.0.1` |
| Relay, gateway | `relay/`, `gateway/` | A studio computer |

Two rules explain most of the design:

- **Records are written once.** A change is a new record beside the old one, never an edit. That is why
  nothing can be lost to two people saving at the same time, and why everything has a history.
- **Clocks are never trusted.** Versions are ordered by the number they claimed, not by when a computer
  thinks they were made.

The files themselves are described in the [record schema](developers_guide/schema.md), and every class and function
in the [Python API](developers_guide/api).
