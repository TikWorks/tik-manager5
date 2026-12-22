"""The sidecar: the engine as a helper process beside the hub.

- ``tik_manager5.sidecar.api``: transport-free JSON-RPC method registry and dispatcher.
- ``tik_manager5.sidecar.server``: HTTP transport on 127.0.0.1 with a bearer token.
- ``tik_manager5.sidecar.discovery``: the per-user discovery file.
- ``tik_manager5.sidecar.serve``: the ``run(argv)`` entrypoint.
- ``tik_manager5.sidecar.client``: a small Python client.

The protocol is documented in ``docs/source/developers_guide/sidecar_protocol.md``.
"""
