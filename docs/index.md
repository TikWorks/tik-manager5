# Tik Manager 5 documentation

Tik Manager 5 keeps every save as its own work version, turns each publish version into a
package others can rely on, and never silently overwrites anyone's work. It uses Tik
Manager 4's terms: project, subproject, task, category, work, work version, publish and
publish version.

## Guides

- [Beta testers: start here](guide/beta-testers.md): install, the hub, every DCC and
  how to report a problem, on one page.
- [User guide](guide/user-guide.md): what artists, leads and admins do, in the hub and
  with `tik`.
- [Developer guide](guide/developer-guide.md): plugin API v1 with a worked example of each
  kind, the TM4 adapter, extensions, publish workflows, driving Tik Manager from your tools.
- [Migrating from Tik Manager 4](guide/migrating-from-tm4.md): commons to studio, users to
  people and roles, localization to local work, purgatory to deleted items, LIVE folders to
  pointers, and the importers.
- [Security model](guide/security-model.md): what each setup really protects.
- [Relay and gateway](guide/relay-and-gateway.md): how they work, what is built, and what
  the studio and the artist each do, step by step.

## Setting up

- [Installing](installing.md): the installers, the DCCs, a studio, a relay, a gateway,
  trackers.
- [Building the packages](guide/packaging.md): `make installer`, `make check` and the
  other `make.bat` / `make` jobs.
- [Testing on Windows](testing-on-windows.md): a click-by-click walk-through from a clean
  machine.

## Reference

- [Command line](reference/cli.md): every `tik` command and option (generated from the code).
- [Sidecar methods](reference/sidecar-methods.md): every JSON-RPC method (generated from the
  code; `engine.describe` returns the same at run time).
- [Sidecar protocol](sidecar-protocol.md): transport, errors, shared shapes, examples.
- [Writing plugins](plugins.md): every plugin attribute, with Maya examples.
- [Record schema](schema.md): records, annotations, pointers and files on disk.
- [Decisions](decisions/0001-stage-0-defaults.md) and designs
  ([people, access and studios](design/people-access-studios.md),
  [local work](design/local-work.md)): why it works the way it does.

## Reading these pages

They read as they are on GitHub, and the hub's **Help > Documentation** opens this page
(a studio can point it at its own wiki in Settings > Help and Support). To browse them as a
site on your own machine: `pip install mkdocs`, then `mkdocs serve` in the repository
(`mkdocs.yml`); nothing in Tik Manager needs it.
