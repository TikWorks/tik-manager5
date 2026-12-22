# Extend Tik Manager

For TDs who want a check of their own, and for developers who drive Tik Manager from their tools or work on
Tik Manager itself.

::::{grid} 1 2 2 2
:gutter: 3

:::{grid-item-card} Write your first check
:link: first-plugin
:link-type: doc

A naming rule, from nothing to running in the Publish window. Ten minutes.
:::
:::{grid-item-card} Writing plugins
:link: plugins
:link-type: doc

Checks, extracts, ingests, hooks and menu tools: every option, with an example of each.
:::
:::{grid-item-card} Publish workflows
:link: workflows
:link-type: doc

Decide the order of the steps, and which run when.
:::
:::{grid-item-card} Drive it from your tools
:link: automation
:link-type: doc

The command line, Python and JSON-RPC.
:::
::::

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

The files themselves are described in the [record schema](../reference/schema.md), and every class and function
in the [Python API](../reference/api).

## Working on Tik Manager itself

[Contributing](contributing.md) gets you a working checkout. The reasons behind the big choices are
written down as [decisions](decisions.md).

```{toctree}
:hidden:
:caption: Extend

first-plugin
plugins
tm4-plugins
workflows
automation
```

```{toctree}
:hidden:
:caption: Contribute

contributing
documentation
packaging
releasing
testing-on-windows
decisions
```
