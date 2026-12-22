# Driving Tik Manager from your tools

Everything the hub does goes through the same engine, and your scripts can use it too. Pick the way
that suits your tool.

- **The command line.** Every command, subcommand and option:
  [reference/cli.md](../reference/cli.md). Commands print JSON with `--json` where they
  offer it, and exit 0 on success.
- **The sidecar.** `tik sidecar` serves the engine as JSON-RPC 2.0 on `127.0.0.1` with a
  per-launch token. `tik_manager5.sidecar.client.SidecarClient.from_discovery()` finds a
  running one. Every method with its params and result:
  [reference/sidecar-methods.md](../reference/sidecar-methods.md); the transport, errors,
  shared shapes and a curl session: [sidecar-protocol.md](../reference/sidecar-protocol.md).
  `engine.describe` returns the same method list at run time.
- **Python.** `tik_manager5.headless.publish_headless(engine, work_version_id)` publishes
  without a DCC; `tik_manager5.workflows.farm.SubprocessHost` runs a workflow's package
  steps in another process.
- **Dependencies (TM5-175).** A tool that brings a publish version into a scene without a
  Tik Manager integration records it: `Engine.record_ingest(work_version_id, input_id,
  route="my_tool")` (sidecar `work_versions.record_ingest`, `tik deps ingest`), and
  `record_removal` when it takes it out. An extractor that reads a publish version names
  it in its element's meta, `self.element(path, role="cache", inputs=[pv_id])`, so the
  publish lists it. `Engine.dependency_closure(id, files=True, verify=False)` (sidecar
  `publish_versions.closure`, `tik deps closure`) returns every version an id reaches
  and every file they are, for an archive, a hand-over or a farm; `publish_headless` and
  `tik publish` check it first and warn about what is missing. The record shape and the
  rules are in [schema.md](../reference/schema.md#dependencies).
