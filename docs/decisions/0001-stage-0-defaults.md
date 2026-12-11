# 0001: Stage 0 defaults

Status: accepted as defaults on 2026-09-26, open to change by Arda.

The roadmap listed four decisions that block the first commit. Work proceeded
on the recommended answers below. Changing any of them later is possible; the
cost of each change is noted.

## 1. Open core

> Superseded by [0016](0016-open-source.md): the whole repository, hub, relay and gateway
> included, is LGPL-3.0-or-later.

The engine (`src/tik_manager5`), the DCC bridge (`bridge/tik_bridge`) and the plugin
API are LGPL-3.0-or-later. The hub, server, relay and hosted gateway will live
in separate, proprietary repositories or top-level folders that are not part of
the LGPL distribution.

Cost of changing: relicensing headers and `pyproject.toml`; no code changes.

## 2. Metadata location

The metadata store lives inside the project at `<project_root>/.tik/`. A
project may instead point at a separate metadata root, as TM4 did, through
`FileStore(root=...)`. The engine never assumes the two share a parent.

Cost of changing: only the default path.

## 3. Hub to engine transport

The sidecar speaks JSON-RPC 2.0 over localhost HTTP on an ephemeral port with a
per-launch bearer token written to a file only the user can read. MCP uses
stdio, never this port.

Cost of changing: one transport module; the message schema is transport-free.

## 4. Phase 1 DCCs

Maya, Houdini, Nuke and Blender. Maya is built first because TM4's Maya
support is the deepest. 3ds Max, Katana, Krita and Trigger 3 are Phase 2
candidates.

## Layout

```
src/tik_manager5/            engine, Python 3.11+, no runtime dependencies, never imports Qt
  core/             ids, records, canonical JSON, errors
  store/            store port, in-memory store, file store
  cache/            disposable local index built from event logs
  engine/           save / increment version / publish rules, authorize()
  plugins/          plugin API v1 and the TM4 adapter
  importers/tm4/    TM4 project importer
  sidecar/          JSON-RPC server for the hub
bridge/tik_bridge/  DCC panel, Python 3.9 syntax, Qt shim, DCC handlers
tests/              unit, contract and concurrency tests
```
